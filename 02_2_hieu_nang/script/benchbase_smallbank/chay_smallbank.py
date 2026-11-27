"""Chạy SmallBank của BenchBase trên PostgreSQL (Docker hqtcsdl-pg16, cổng 5433) hoặc MySQL (máy thật).

BenchBase (commit 33c0047, 13/12/2025) clone ở ../../../benchbase (thư mục cạnh hqtcsdl). Bản này đòi
Java 23 nhưng máy chỉ có Java 21, nên build bằng
  mvn -B clean package -P postgres -DskipTests -Djava.version=21 -Dmaven.compiler.source=21 -Dmaven.compiler.target=21
(rồi -P mysql) và giải nén target/*.tgz vào benchbase/dist/benchbase-postgres, benchbase/dist/benchbase-mysql.

Mật khẩu không ghi vào file nào: file cấu hình XML sinh ra chỉ chứa ${env:BB_USER} / ${env:BB_PASS},
script đặt hai biến môi trường này cho tiến trình Java lúc chạy (MySQL lấy từ biến môi trường
MYSQL_*, PostgreSQL dùng mật khẩu thử nghiệm của container).

Mỗi lượt chạy thu về:
- từ file raw.csv của BenchBase (chỉ transaction xong trong cửa sổ đo): số transaction và độ trễ
  p50/p95/p99 tách transaction đọc (Balance) và ghi (5 loại còn lại), số transaction của từng tiến trình;
- từ histograms.json (mỗi LẦN THỬ một mục): completed, aborted (hủy chủ động vì thiếu tiền),
  rejected (bị hệ hủy rồi chạy lại), unexpected (lỗi không chạy lại, ví dụ deadlock 40P01 của PG);
- phía máy chủ: MySQL hiệu Innodb_row_lock_waits / _time, lock_deadlocks, lock_timeouts;
  PostgreSQL lấy mẫu số phiên chờ khóa và đếm lý do hủy trong log của container
  (read/write dependencies = SSI, concurrent update = hai transaction sửa cùng dòng, deadlock).

Dùng:
  python chay_smallbank.py nap  pg 0.01            # tạo bảng, nạp dữ liệu, lưu bản gốc số dư
  python chay_smallbank.py chay pg SERIALIZABLE 0.01 8 15 15,15,15,25,15,15 ra/thu   # [warmup] [retries]
"""
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8")
# Thư mục chứa benchbase-postgres/ và benchbase-mysql/ đã build (xem README)
GOC_BB = Path(os.environ.get("BENCHBASE_DIST", Path(__file__).resolve().parent / "benchbase" / "dist"))
LOAI = ["Amalgamate", "Balance", "DepositChecking", "SendPayment", "TransactSavings", "WriteCheck"]
# SmallBank mở rộng (smallbank_mo_rong.patch): thêm transaction chỉ đọc Report (sao kê 100 khách liên tiếp)
# và các tham số XML hotspot_size / hotspot_pct / report_size. Cấu hình 7 trọng số thì dùng danh sách này.
LOAI_MO_RONG = LOAI + ["Report"]
LOAI_DOC = {"Balance", "Report"}
LAY_MAU_GIAY = 0.02
CONTAINER_PG = "hqtcsdl-pg16"
LY_DO_PG = {"ssi": "read/write dependencies", "cap_nhat_dong_thoi": "due to concurrent update",
            "deadlock": "deadlock detected"}


def thong_tin(he):
    if he == "pg":
        return {"dir": GOC_BB / "benchbase-postgres", "type": "POSTGRES", "driver": "org.postgresql.Driver",
                "url": "jdbc:postgresql://127.0.0.1:5433/benchbase?sslmode=disable&amp;"
                       "ApplicationName=smallbank&amp;reWriteBatchedInserts=true",
                "user": "postgres", "pass": "pg"}
    e = {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}
    host, port = e.get("MYSQL_HOST", "127.0.0.1"), e.get("MYSQL_PORT", "3306")
    return {"dir": GOC_BB / "benchbase-mysql", "type": "MYSQL", "driver": "com.mysql.cj.jdbc.Driver",
            "url": f"jdbc:mysql://{host}:{port}/benchbase?rewriteBatchedStatements=true&amp;"
                   "allowPublicKeyRetrieval=True&amp;sslMode=DISABLED",
            "user": e["MYSQL_USER"], "pass": e["MYSQL_PASS"]}


def cau_hinh(tt, muc, sf, khach, giay, weights, retries, warmup, them=None):
    ds = LOAI_MO_RONG if len(weights.split(",")) == len(LOAI_MO_RONG) else LOAI
    loai = "\n".join(f"    <transactiontype><name>{t}</name></transactiontype>" for t in ds)
    tham_so = "".join(f"  <{k}>{v}</{k}>\n" for k, v in (them or {}).items())
    return f"""<?xml version="1.0"?>
<parameters>
{tham_so}  <type>{tt['type']}</type>
  <driver>{tt['driver']}</driver>
  <url>{tt['url']}</url>
  <username>${{env:BB_USER}}</username>
  <password>${{env:BB_PASS}}</password>
  <reconnectOnConnectionFailure>true</reconnectOnConnectionFailure>
  <isolation>TRANSACTION_{muc}</isolation>
  <batchsize>128</batchsize>
  <retries>{retries}</retries>
  <scalefactor>{sf}</scalefactor>
  <terminals>{khach}</terminals>
  <works>
    <work>
      <warmup>{warmup}</warmup>
      <time>{giay}</time>
      <rate>unlimited</rate>
      <weights>{weights}</weights>
    </work>
  </works>
  <transactiontypes>
{loai}
  </transactiontypes>
</parameters>
"""


def ket_noi_bb(he):
    return ket_noi.pg("benchbase") if he == "pg" else ket_noi.mysql("benchbase")


def tao_csdl(he):
    if he == "pg":
        c = ket_noi.pg("postgres")
        cur = c.cursor()
        cur.execute("SELECT 1 FROM pg_database WHERE datname = 'benchbase'")
        if not cur.fetchone():
            cur.execute("CREATE DATABASE benchbase")
    else:
        c = ket_noi.mysql("mysql")
        c.cursor().execute("CREATE DATABASE IF NOT EXISTS benchbase")
    c.close()


def luu_ban_goc(he):
    """Chép số dư vừa nạp sang bk_savings / bk_checking để mỗi lượt bắt đầu từ cùng dữ liệu."""
    c = ket_noi_bb(he)
    cur = c.cursor()
    for t in ("savings", "checking"):
        cur.execute(f"DROP TABLE IF EXISTS bk_{t}")
        cur.execute(f"CREATE TABLE bk_{t} AS SELECT * FROM {t}")
    c.close()


def khoi_phuc(he):
    """Số dư cạn dần khi chạy (Amalgamate dồn hết tiền của một khách), nên trả về bản gốc trước mỗi lượt.
    TRUNCATE cho bảng mới tinh (PostgreSQL không còn phiên bản chết từ lượt trước)."""
    c = ket_noi_bb(he)
    cur = c.cursor()
    for t in ("savings", "checking"):
        cur.execute(f"TRUNCATE TABLE {t}")
        cur.execute(f"INSERT INTO {t} SELECT * FROM bk_{t}")
    cur.execute("ANALYZE savings, checking" if he == "pg" else "ANALYZE TABLE savings, checking")
    if he == "my":
        cur.fetchall()
    c.close()


def dem_may_chu(he):
    c = ket_noi_bb(he)
    cur = c.cursor()
    if he == "pg":
        cur.execute("SELECT pg_stat_clear_snapshot()")
        cur.execute("SELECT deadlocks FROM pg_stat_database WHERE datname = 'benchbase'")
        d = {"deadlocks": int(cur.fetchone()[0])}
    else:
        cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Innodb_row_lock_waits','Innodb_row_lock_time')")
        d = {k: int(v) for k, v in cur.fetchall()}
        cur.execute("SELECT NAME, COUNT FROM information_schema.INNODB_METRICS "
                    "WHERE NAME IN ('lock_deadlocks','lock_timeouts')")
        d.update({k: int(v) for k, v in cur.fetchall()})
    c.close()
    return d


def lay_mau_pg(khach, dung, kq):
    """Đếm số phiên chờ khóa, chỉ lấy mẫu khi đủ các tiến trình BenchBase đã kết nối."""
    c = ket_noi.pg("benchbase")
    cur = c.cursor()
    mau = tong = 0
    while not dung.is_set():
        cur.execute("SELECT count(*), count(*) FILTER (WHERE wait_event_type = 'Lock') FROM pg_stat_activity "
                    "WHERE datname = 'benchbase' AND application_name = 'smallbank'")
        n, cho = cur.fetchone()
        if n >= khach:
            mau += 1
            tong += cho
        time.sleep(LAY_MAU_GIAY)
    c.close()
    kq.update(so_mau=mau, phien_cho_khoa_tb=round(tong / mau, 3) if mau else None)


def lay_mau_my(khach, dung, kq, chu_ky=0.1):
    """Đối chiếu với bộ đếm Innodb_row_lock_time: đếm số transaction đang chờ khóa dòng
    (performance_schema.data_lock_waits). Chu kỳ 0,1 s để ít ảnh hưởng tới phép đo (bảng này đọc
    cấu trúc khóa của InnoDB)."""
    c = ket_noi.mysql("mysql")
    cur = c.cursor()
    mau = tong = 0
    while not dung.is_set():
        cur.execute("SELECT COUNT(*) FROM performance_schema.threads WHERE PROCESSLIST_DB = 'benchbase'")
        n = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT REQUESTING_ENGINE_TRANSACTION_ID) FROM performance_schema.data_lock_waits")
        cho = cur.fetchone()[0]
        if n >= khach:
            mau += 1
            tong += cho
        time.sleep(chu_ky)
    c.close()
    kq.update(so_mau=mau, phien_cho_khoa_tb=round(tong / mau, 3) if mau else None)


def url_chi_doc(tt):
    """Mọi transaction của kết nối là READ ONLY (khai báo như ứng dụng báo cáo nên làm)."""
    if tt["type"] == "POSTGRES":
        return tt["url"] + "&amp;options=-c%20default_transaction_read_only%3Don"
    return tt["url"] + "&amp;sessionVariables=transaction_read_only%3DON"


def ly_do_huy_pg(t0, t1):
    """Đếm thông báo lỗi trong log của container trong khoảng [t0, t1] (giờ Unix)."""
    def rfc(t):
        return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    p = subprocess.run(["docker", "logs", CONTAINER_PG, "--since", rfc(t0), "--until", rfc(t1)],
                       capture_output=True, text=True, encoding="utf8", errors="replace")
    log = p.stdout + p.stderr
    d = {k: log.count(m) for k, m in LY_DO_PG.items()}
    d["ma_ly_do_ssi"] = dict(Counter(re.sub(r"\d+", "N", x) for x in re.findall(r"Reason code: ([^.\n]+)", log)))
    return d


def java(tt, cfg, ra, *co):
    env = dict(os.environ, BB_USER=tt["user"], BB_PASS=tt["pass"])
    lenh = ["java", "-jar", "benchbase.jar", "-b", "smallbank", "-c", str(cfg), *co, "-d", str(ra)]
    with open(ra / "benchbase.log", "a", encoding="utf8") as log:
        p = subprocess.run(lenh, cwd=tt["dir"], env=env, stdout=log, stderr=subprocess.STDOUT)
    if p.returncode:
        raise SystemExit(f"BenchBase thoát với mã {p.returncode}, xem {ra / 'benchbase.log'}")


def kiem_khong_lo_mat_khau(tt, ra):
    if tt["type"] == "POSTGRES":  # mật khẩu thử nghiệm 'pg' trùng với mọi chữ "postgresql", không kiểm được
        return
    for f in ra.rglob("*"):
        if f.is_file() and tt["pass"].encode() in f.read_bytes():
            raise SystemExit(f"CẢNH BÁO: mật khẩu xuất hiện trong {f}, xóa thư mục kết quả này")


def phan_vi(x, q):
    if not x:
        return None
    x = sorted(x)
    return round(x[min(len(x) - 1, int(q * len(x)))] / 1000, 2)


def doc_raw(f, giay):
    tre = defaultdict(list)
    moi_loai, moi_khach = Counter(), Counter()
    with open(f, encoding="utf8") as h:
        for d in csv.DictReader(h):
            t = d["Transaction Name"]
            us = int(d["Latency (microseconds)"])
            tre["doc" if t in LOAI_DOC else "ghi"].append(us)
            if t == "Report":
                tre["sao_ke"].append(us)
            elif t == "Balance":
                tre["doc_diem"].append(us)
            moi_loai[t] += 1
            moi_khach[d["Worker Id (start number)"]] += 1
    tre["tat_ca"] = tre["doc"] + tre["ghi"]
    return {"so_tx": sum(moi_loai.values()), "moi_loai": dict(moi_loai),
            "moi_khach": [moi_khach[k] for k in sorted(moi_khach, key=int)],
            "tre_ms": {k: {"p50": phan_vi(v, .5), "p95": phan_vi(v, .95), "p99": phan_vi(v, .99),
                           "max": phan_vi(v, 1)} for k, v in tre.items()}}


def doc_histogram(f):
    h = json.loads(f.read_text(encoding="utf8"))
    return {trang_thai: {k.split(".")[-1].split("/")[0]: v for k, v in muc.get("HISTOGRAM", {}).items()}
            for trang_thai, muc in h.items()}


def nap(he, sf):
    tt = thong_tin(he)
    tao_csdl(he)
    ra = Path(__file__).resolve().parent / "ra" / f"nap_{he}_{sf}"
    ra.mkdir(parents=True, exist_ok=True)
    cfg = ra / "cau_hinh.xml"
    cfg.write_text(cau_hinh(tt, "SERIALIZABLE", sf, 8, 10, "15,15,15,25,15,15", 3, 0), encoding="utf8")
    t = time.time()
    java(tt, cfg, ra, "--create=true", "--load=true", "--execute=false")
    kiem_khong_lo_mat_khau(tt, ra)
    luu_ban_goc(he)
    print(f"đã nạp {he} scalefactor {sf} trong {time.time() - t:.0f} s")


def chay(he, muc, sf, khach, giay, weights, ra, warmup=3, retries=50, giu_raw=False, them=None):
    tt = thong_tin(he)
    ra = Path(ra).resolve()
    ra.mkdir(parents=True, exist_ok=True)
    cfg = ra / "cau_hinh.xml"
    cfg.write_text(cau_hinh(tt, muc, sf, khach, giay, weights, retries, warmup, them), encoding="utf8")
    khoi_phuc(he)
    truoc = dem_may_chu(he)
    mau, dung = {}, threading.Event()
    th = threading.Thread(target=lay_mau_pg, args=(khach, dung, mau)) if he == "pg" else None
    if th:
        th.start()
    t0 = time.time()
    java(tt, cfg, ra, "--create=false", "--load=false", "--execute=true", "-jh", str(ra / "histograms.json"))
    t1 = time.time()
    dung.set()
    if th:
        th.join()
    sau = dem_may_chu(he)
    kiem_khong_lo_mat_khau(tt, ra)
    kq = {"he": he, "muc": muc, "scalefactor": sf, "khach": khach, "giay": giay, "warmup": warmup,
          "weights": weights, "them": them or {}, "may_chu": {k: sau[k] - truoc.get(k, 0) for k in sau}, **mau,
          "giay_thuc": round(t1 - t0, 1)}  # thời gian chạy Java; lớn bất thường nghĩa là máy đã ngủ giữa lượt
    if t1 - t0 > giay + warmup + 120:
        raise RuntimeError(f"lượt chạy mất {t1 - t0:.0f} s (máy ngủ?), bỏ kết quả {ra}")
    if he == "pg":
        kq["ly_do_huy_pg"] = ly_do_huy_pg(t0 - 1, t1 + 1)
    s = json.loads(next(ra.glob("*.summary.json")).read_text(encoding="utf8"))
    kq["thong_luong_benchbase"] = s.get("Throughput (requests/second)")
    kq["trang_thai"] = doc_histogram(ra / "histograms.json")
    raw = next(ra.glob("*.raw.csv"))
    kq.update(doc_raw(raw, giay))
    if not giu_raw:  # raw.csv và CSV theo từng loại mỗi lượt vài MB, số liệu cần đã nằm trong tom_tat.json
        for f in list(ra.glob("*.raw.csv")) + list(ra.glob("*.results.*.csv")):
            f.unlink()
    (ra / "tom_tat.json").write_text(json.dumps(kq, ensure_ascii=False, indent=1), encoding="utf8")
    return kq


def chay_doi(he, muc, sf, khach_gd, khach_bc, giay, report_size, ra, hotspot_pct=25, warmup=3, retries=50,
             bc_chi_doc=True, weights_bc="0,0,0,0,0,0,100", hotspot_size=100, hotspot_sat=False):
    """Hai tiến trình BenchBase chạy cùng lúc trên cùng CSDL (như CH-benCHmark tách khách giao dịch và
    khách phân tích): khach_gd phiên giao dịch theo tỉ lệ chuẩn của SmallBank (không có Report) và
    khach_bc phiên chỉ chạy Report đọc report_size khách liên tiếp, khai báo READ ONLY (bc_chi_doc).
    khach_bc = 0 là mốc không có báo cáo.
    Tài khoản nóng theo hằng số gốc của SmallBank (HOTSPOT_FIXED_SIZE 100, HOTSPOT_PERCENTAGE 25).
    Số phiên chờ khóa được lấy mẫu ở cả hai hệ (PG 0,02 s, MySQL 0,1 s)."""
    tt = thong_tin(he)
    ra = Path(ra).resolve()
    nhom = {"giao_dich": (khach_gd, "15,15,15,25,15,15,0", tt)}
    if khach_bc:
        nhom["bao_cao"] = (khach_bc, weights_bc, dict(tt, url=url_chi_doc(tt)) if bc_chi_doc else tt)
    them = {"hotspot_size": hotspot_size, "hotspot_pct": hotspot_pct, "report_size": max(report_size, 1)}
    if hotspot_sat:  # tài khoản nóng là mã 0..hotspot_size-1, nằm cạnh nhau (như dữ liệu mới nhất)
        them["hotspot_adjacent"] = "true"
    for ten, (k, w, t) in nhom.items():
        (ra / ten).mkdir(parents=True, exist_ok=True)
        (ra / ten / "cau_hinh.xml").write_text(cau_hinh(t, muc, sf, k, giay, w, retries, warmup, them),
                                               encoding="utf8")
    khoi_phuc(he)
    truoc = dem_may_chu(he)
    mau, dung = {}, threading.Event()
    th = threading.Thread(target=lay_mau_pg if he == "pg" else lay_mau_my, args=(khach_gd + khach_bc, dung, mau))
    th.start()
    env = dict(os.environ, BB_USER=tt["user"], BB_PASS=tt["pass"])
    t0 = time.time()
    ps = {}
    for ten in nhom:
        d = ra / ten
        lenh = ["java", "-jar", "benchbase.jar", "-b", "smallbank", "-c", str(d / "cau_hinh.xml"),
                "--create=false", "--load=false", "--execute=true", "-jh", str(d / "histograms.json"), "-d", str(d)]
        ps[ten] = (subprocess.Popen(lenh, cwd=tt["dir"], env=env, stdout=open(d / "benchbase.log", "a"),
                                    stderr=subprocess.STDOUT))
    ma = {ten: p.wait() for ten, p in ps.items()}
    t1 = time.time()
    dung.set()
    if th:
        th.join()
    sau = dem_may_chu(he)
    if any(ma.values()):
        raise SystemExit(f"BenchBase thoát với mã {ma}, xem {ra}/*/benchbase.log")
    kiem_khong_lo_mat_khau(tt, ra)
    if t1 - t0 > giay + warmup + 120:
        raise RuntimeError(f"lượt chạy mất {t1 - t0:.0f} s (máy ngủ?), bỏ kết quả {ra}")
    kq = {"he": he, "muc": muc, "scalefactor": sf, "khach_gd": khach_gd, "khach_bc": khach_bc, "giay": giay,
          "warmup": warmup, "report_size": report_size if khach_bc else 0, "them": them,
          "may_chu": {k: sau[k] - truoc.get(k, 0) for k in sau}, **mau, "giay_thuc": round(t1 - t0, 1)}
    if he == "pg":
        kq["ly_do_huy_pg"] = ly_do_huy_pg(t0 - 1, t1 + 1)
    for ten in nhom:
        d = ra / ten
        o = {"trang_thai": doc_histogram(d / "histograms.json")}
        o.update(doc_raw(next(d.glob("*.raw.csv")), giay))
        for f in list(d.glob("*.raw.csv")) + list(d.glob("*.results.*.csv")):
            f.unlink()
        kq[ten] = o
    (ra / "tom_tat.json").write_text(json.dumps(kq, ensure_ascii=False, indent=1), encoding="utf8")
    return kq


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "nap":
        nap(a[1], a[2])
    else:
        r = chay(a[1], a[2], a[3], int(a[4]), int(a[5]), a[6], a[7], *(int(x) for x in a[8:10]), giu_raw=True)
        print(json.dumps(r, ensure_ascii=False, indent=1))

"""Đo thử (pilot) tải SIBench trên hai hệ, ở REPEATABLE READ và SERIALIZABLE.

SIBench (Cahill 2008; Ports & Grittner 2012, mục 8.1): bảng N cặp (khóa, giá trị). Transaction truy vấn
quét cả bảng tìm khóa có giá trị nhỏ nhất; transaction cập nhật tăng giá trị của một khóa ngẫu nhiên.
Ở đây tỉ lệ truy vấn chỉnh được (ty_le_doc) để tạo tải chủ yếu đọc.

Mỗi tiến trình khách giữ một kết nối, chạy liên tục trong THOI_GIAN giây (bỏ LAM_NONG giây đầu).
Lỗi tuần tự hóa / deadlock / hết thời gian chờ khóa -> chạy lại đúng transaction đó (đếm số lần chạy lại);
độ trễ tính từ lần thử đầu tới lần commit thành công. Số lần chờ khóa lấy từ máy chủ:
MySQL: Innodb_row_lock_waits, lock_deadlocks, lock_timeouts; PostgreSQL: lấy mẫu pg_stat_activity
(wait_event_type = 'Lock') mỗi 20 ms.
Dùng: python 02_do_thu_sibench.py [so_khach=8] [N=1000] [thoi_gian=15] [ty_le_doc=0.5,0.9] [file_json]"""
import json
import multiprocessing as mp
import random
import statistics
import sys
import time

import ket_noi

LOI_THU_LAI = {"40001", "40P01", 1213, 1205}


def tao_bang(he, n):
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    cur.execute("DROP TABLE IF EXISTS sibench")
    cur.execute("CREATE TABLE sibench (id int PRIMARY KEY, gia_tri int NOT NULL)")
    if he == "pg":
        cur.execute(f"INSERT INTO sibench SELECT g, 0 FROM generate_series(1, {n}) g")
        cur.execute("VACUUM ANALYZE sibench")
    else:
        cur.executemany("INSERT INTO sibench VALUES (%s, 0)", [(i,) for i in range(1, n + 1)])
        cur.execute("ANALYZE TABLE sibench")
        cur.fetchall()
    c.close()


def khach(he, muc, chi_doc, n, ty_le_doc, t_bat_dau, t_ket_thuc, lam_nong, hang_ra, seed):
    rnd = random.Random(seed)
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    if he == "my":
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {muc}")
    kq = {"doc": [], "ghi": [], "thu_lai": {"doc": 0, "ghi": 0}, "loi": {}}
    while time.time() < t_bat_dau:
        time.sleep(0.001)
    while True:
        bay_gio = time.time()
        if bay_gio >= t_ket_thuc:
            break
        loai = "doc" if rnd.random() < ty_le_doc else "ghi"
        k = rnd.randint(1, n)
        t0 = time.perf_counter()
        so_lan = 0
        while True:
            try:
                if he == "pg":
                    ro = " READ ONLY" if (chi_doc and loai == "doc") else ""
                    cur.execute(f"BEGIN ISOLATION LEVEL {muc}{ro}")
                else:
                    cur.execute("START TRANSACTION READ ONLY" if (chi_doc and loai == "doc") else "START TRANSACTION")
                if loai == "doc":
                    cur.execute("SELECT id FROM sibench ORDER BY gia_tri, id LIMIT 1")
                    cur.fetchall()
                else:
                    cur.execute("UPDATE sibench SET gia_tri = gia_tri + 1 WHERE id = %s", (k,))
                cur.execute("COMMIT")
                break
            except Exception as e:
                ma = getattr(e, "pgcode", None) or (e.args[0] if e.args else None)
                try:
                    cur.execute("ROLLBACK")
                except Exception:
                    pass
                if ma not in LOI_THU_LAI:
                    raise
                so_lan += 1
                if bay_gio >= t_bat_dau + lam_nong:  # chỉ đếm lỗi của transaction trong thời gian đo
                    kq["loi"][str(ma)] = kq["loi"].get(str(ma), 0) + 1
        if bay_gio >= t_bat_dau + lam_nong:
            kq[loai].append((time.perf_counter() - t0) * 1000)
            kq["thu_lai"][loai] += so_lan
    c.close()
    hang_ra.put(kq)


def chi_so_may_chu(he):
    if he == "my":
        c = ket_noi.mysql("mysql")
        cur = c.cursor()
        cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Innodb_row_lock_waits','Innodb_row_lock_time')")
        d = {k: int(v) for k, v in cur.fetchall()}
        cur.execute("SELECT NAME, COUNT FROM information_schema.INNODB_METRICS "
                    "WHERE NAME IN ('lock_deadlocks','lock_timeouts')")
        d.update({k: int(v) for k, v in cur.fetchall()})
        c.close()
        return d
    return {}


def lay_mau_pg(t_bat_dau, t_ket_thuc, hang_ra):
    c = ket_noi.pg()
    cur = c.cursor()
    mau, cho = 0, 0
    while time.time() < t_ket_thuc:
        if time.time() >= t_bat_dau:
            cur.execute("SELECT count(*) FILTER (WHERE wait_event_type = 'Lock'), count(*) FROM pg_stat_activity "
                        "WHERE datname = 'ssilab' AND state = 'active' AND pid <> pg_backend_pid()")
            a, _ = cur.fetchone()
            mau += 1
            cho += a
        time.sleep(0.02)
    c.close()
    hang_ra.put({"so_mau": mau, "tong_phien_cho_khoa": cho})


def p(x, q):
    if not x:
        return None
    x = sorted(x)
    return round(x[min(len(x) - 1, int(q * len(x)))], 2)


def mot_lan_do(he, muc, chi_doc, so_khach, n, ty_le_doc, thoi_gian, lam_nong):
    tao_bang(he, n)
    truoc = chi_so_may_chu(he)
    hang = mp.Queue()
    t_bd = time.time() + 2
    t_kt = t_bd + lam_nong + thoi_gian
    ps = [mp.Process(target=khach, args=(he, muc, chi_doc, n, ty_le_doc, t_bd, t_kt, lam_nong, hang, i))
          for i in range(so_khach)]
    mau = None
    if he == "pg":
        mau = mp.Process(target=lay_mau_pg, args=(t_bd + lam_nong, t_kt, hang))
        mau.start()
    for x in ps:
        x.start()
    kq = [hang.get() for _ in range(so_khach + (1 if mau else 0))]
    for x in ps + ([mau] if mau else []):
        x.join()
    sau = chi_so_may_chu(he)
    mau_kq = next((r for r in kq if "so_mau" in r), None)
    kq = [r for r in kq if "so_mau" not in r]
    doc = [v for r in kq for v in r["doc"]]
    ghi = [v for r in kq for v in r["ghi"]]
    loi = {}
    for r in kq:
        for k, v in r["loi"].items():
            loi[k] = loi.get(k, 0) + v
    out = {
        "he": he, "muc": muc, "chi_doc": chi_doc, "so_khach": so_khach, "N": n, "ty_le_doc": ty_le_doc,
        "tps": round((len(doc) + len(ghi)) / thoi_gian, 1),
        "tps_doc": round(len(doc) / thoi_gian, 1), "tps_ghi": round(len(ghi) / thoi_gian, 1),
        "doc_p50": p(doc, .5), "doc_p95": p(doc, .95), "doc_p99": p(doc, .99),
        "ghi_p50": p(ghi, .5), "ghi_p95": p(ghi, .95), "ghi_p99": p(ghi, .99),
        "thu_lai_doc": sum(r["thu_lai"]["doc"] for r in kq), "thu_lai_ghi": sum(r["thu_lai"]["ghi"] for r in kq),
        "loi": loi,
    }
    if he == "my":
        out["cho_khoa"] = {k: sau[k] - truoc.get(k, 0) for k in sau}
    else:
        out["cho_khoa"] = {"ty_le_phien_dang_cho_khoa_tb": round(mau_kq["tong_phien_cho_khoa"] / max(1, mau_kq["so_mau"]), 2)}
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
    so_khach = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    thoi_gian = float(sys.argv[3]) if len(sys.argv) > 3 else 15
    ds_ty_le = [float(x) for x in (sys.argv[4] if len(sys.argv) > 4 else "0.5,0.9").split(",")]
    file_out = sys.argv[5] if len(sys.argv) > 5 else "ket_qua_thu_sibench.json"
    ket_noi.tao_csdl()
    tat_ca = []
    for ty_le in ds_ty_le:
        for he, muc, chi_doc in [("pg", "REPEATABLE READ", False), ("pg", "SERIALIZABLE", False),
                                 ("pg", "SERIALIZABLE", True), ("my", "REPEATABLE READ", False),
                                 ("my", "SERIALIZABLE", False), ("my", "SERIALIZABLE", True)]:
            r = mot_lan_do(he, muc, chi_doc, so_khach, n, ty_le, thoi_gian, 3)
            tat_ca.append(r)
            print(f"{he} {muc:15s} ro={int(chi_doc)} đọc={ty_le:.2f}: {r['tps']:8.1f} tx/s | đọc p95 {r['doc_p95']} ms"
                  f" | ghi p95 {r['ghi_p95']} ms | thử lại đọc/ghi {r['thu_lai_doc']}/{r['thu_lai_ghi']}"
                  f" | lỗi {r['loi']} | chờ {r['cho_khoa']}")
    json.dump(tat_ca, open(file_out, "w", encoding="utf8"), ensure_ascii=False, indent=1)

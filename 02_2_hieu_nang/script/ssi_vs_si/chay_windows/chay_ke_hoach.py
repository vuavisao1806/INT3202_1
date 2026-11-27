"""Chạy lưới rút gọn của các thí nghiệm SSI_vs_SI trên máy Windows, theo kiểu XEN KẼ.

Tốc độ máy này đổi theo thời gian (độ trễ một round trip dao động khoảng 3 lần trong vài chục phút).
Script gốc chạy hết cấu hình này rồi mới sang cấu hình khác, nên một lần máy chậm đi rơi trọn vào một
cấu hình. Ở đây mỗi bước là MỘT điểm đo (một N / một hot / một RO), chạy mọi cấu hình sát nhau, 1 lần;
lặp 2 vòng, vòng sau đảo thứ tự cấu hình và thứ tự điểm đo, đổi seed. Tỉ số SSI/SI, SER/RR tính
theo cặp trong cùng một bước.

Trước mỗi bước đo độ trễ round trip (SELECT 1) tới hai server, ghi vào ket_qua/tham_do.csv.
Bước đã xong có file ket_qua/xong/<bước> và được bỏ qua khi chạy lại lệnh.

Dùng: PYTHONUTF8=1 python chay_ke_hoach.py [tiền tố bước ...]   (ví dụ: sibench smallbank)
"""
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
KQ = HERE / "ket_qua"
NGAN = ["--warmup", "5", "--duration", "20"]
VE = {"TICKET_QUOTA_SCALE": "0.1"}          # 3.600 vé thay vì 36.000; --users cũng chia 10
SI4 = ["pg-si", "pg-ssi", "my-ser-ac0", "my-ser-ac1"]
CFG5 = ["pg-si", "pg-ssi", "pg-ssi-noro", "my-rr", "my-ser"]
VONG = 2


def xoay(ds, r):
    return ds if r % 2 == 0 else ds[::-1]


def ke_hoach():
    b = []
    for r in range(VONG):
        for n, w in xoay([(n, w) for n in (10, 100, 1000, 10000) for w in (1, 4, 16)], r):
            b.append((f"sibench_v{r}_n{n}_w{w}", "sibench",
                      ["sibench", *xoay(SI4, r), "--rows", str(n), "--workers", str(w), *NGAN, "--reps", "1",
                       "--seed", str(42 + r), "--out", "ket_qua/sibench"], {}))
    for r in range(VONG):
        for h in xoay(["10", "100", "1000", "10000", "all"], r):
            b.append((f"smallbank_v{r}_h{h}", "smallbank",
                      ["smallbank", "--seed", str(42 + r), "run", *xoay(CFG5, r), "--hot", h, *NGAN, "--reps", "1",
                       "--out", "ket_qua/smallbank"], {}))
    b += [("ticket_nap_pg", "ticket", ["ticket", "load", "--engine", "pg"], VE),
          ("ticket_nap_my", "ticket", ["ticket", "load", "--engine", "my"], VE)]
    # Bán vé: script gốc đã chạy mọi cấu hình sát nhau ở từng điểm đo.
    T = ["pg-si", "pg-ssi", "my-ser"]
    for ten, mode, cost, users, workers, reps in [
            ("g2_counter", "counter", "cheap,expensive", "10000", "1,4,16,64", "2"),
            ("g1_count_insert", "count-insert", "cheap", "10000", "1,4,16,64", "2"),
            ("g4_pay_inside", "counter", "pay-inside", "10000", "16,64", "1"),
            ("g3_10x", "counter", "cheap,expensive", "100000", "16,64", "1"),
            ("g5_count_insert_expensive", "count-insert", "expensive", "10000", "1,4,16,64", "1")]:
        b.append((f"ticket_{ten}", "ticket",
                  ["ticket", "run", *T, "--mode", mode, "--cost", cost, "--users", users, "--workers", workers,
                   "--reps", reps, "--out", "ket_qua/ticket"], VE))
    for r in range(VONG):
        for ro in xoay(["0", "std", "20", "40", "60", "80", "100"], r):
            b.append((f"dbt2pp_v{r}_ro{ro}", "dbt2pp",
                      ["dbt2pp", "--seed", str(42 + r), "run", *xoay(CFG5, r), "--ro-fractions", ro, *NGAN,
                       "--reps", "1", "--out", "ket_qua/dbt2pp"], {}))
    return b


def tham_do():
    """Trung vị độ trễ SELECT 1 (ms) tới PG và MySQL, 200 lần mỗi bên."""
    import psycopg2
    import pymysql
    e = {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}
    kq = []
    for mo in (lambda: psycopg2.connect(host="127.0.0.1", port=5433, user="postgres", password="pg", dbname="postgres"),
               lambda: pymysql.connect(host=e.get("MYSQL_HOST", "127.0.0.1"), port=int(e.get("MYSQL_PORT", 3306)),
                                       user=e["MYSQL_USER"], password=e["MYSQL_PASS"])):
        try:
            c = mo()
            cur = c.cursor()
            ts = []
            for _ in range(200):
                t = time.perf_counter()
                cur.execute("SELECT 1")
                cur.fetchall()
                ts.append((time.perf_counter() - t) * 1000)
            c.close()
            kq.append(round(statistics.median(ts), 3))
        except Exception:  # noqa: BLE001
            kq.append(None)
    return kq


def trang_thai():
    b = psutil.sensors_battery()
    pin = "?" if b is None else f"{b.percent:.0f}%{' sạc' if b.power_plugged else ' PIN'}"
    return pin, round(psutil.virtual_memory().available / 2**30, 2)


def main():
    if sys.platform == "win32":
        # Không cho Windows ngủ khi rảnh chừng nào tiến trình này còn chạy (không đổi cài đặt; gập máy vẫn ngủ).
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    chon = sys.argv[1:]
    (KQ / "xong").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8="1")
    buoc = [x for x in ke_hoach() if not chon or any(x[0].startswith(c) for c in chon)]
    t_bd, da_chay = time.time(), 0
    f_td = KQ / "tham_do.csv"
    if not f_td.exists():
        f_td.write_text("luc,buoc,pg_rtt_ms,my_rtt_ms,pin,ram_trong_gb\n", encoding="utf8")
    for i, (ten, nhom, args, them) in enumerate(buoc):
        xong = KQ / "xong" / ten
        if xong.exists():
            continue
        b = psutil.sensors_battery()
        if b is not None and (not b.power_plugged or b.percent < 15):
            print(f"[{time.strftime('%H:%M:%S')}] DỪNG trước {ten}: pin {b.percent:.0f}%, "
                  f"{'cắm sạc' if b.power_plugged else 'đang chạy pin'}. Cắm sạc rồi chạy lại lệnh.", flush=True)
            sys.exit(2)
        pg, my = tham_do()
        pin, ram = trang_thai()
        luc = time.strftime("%H:%M:%S")
        with open(f_td, "a", encoding="utf8") as h:
            h.write(f"{time.strftime('%Y-%m-%d')} {luc},{ten},{pg},{my},{pin},{ram}\n")
        t0 = time.time()
        with open(KQ / f"{nhom}.log", "a", encoding="utf8") as log:
            log.write(f"\n# [{luc}] {ten}: rtt pg {pg} ms, my {my} ms, pin {pin}, RAM trống {ram} GB\n"
                      f"# {' '.join(args)} {them}\n")
            log.flush()
            r = subprocess.run([sys.executable, str(HERE / "chay.py"), *args], cwd=HERE,
                               env=dict(env, **them), stdout=log, stderr=subprocess.STDOUT)
        da_chay += 1
        con = (time.time() - t_bd) / da_chay * (len(buoc) - i - 1) / 60
        if r.returncode != 0:
            print(f"[{luc}] ✘ {ten} lỗi (mã {r.returncode}), xem ket_qua/{nhom}.log", flush=True)
            sys.exit(1)
        xong.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf8")
        print(f"[{luc}] ✔ {ten} ({(time.time() - t0) / 60:.1f} phút; rtt pg {pg} / my {my} ms; pin {pin}; "
              f"còn ~{con:.0f} phút)", flush=True)
        if i + 1 == len(buoc) or buoc[i + 1][1] != nhom:
            print(f"=== XONG NHÓM {nhom} lúc {time.strftime('%H:%M:%S')}", flush=True)
    print("XONG TẤT CẢ", flush=True)


if __name__ == "__main__":
    main()

"""Đối chứng: cùng hàm SQL nhưng khai báo PARALLEL UNSAFE (mặc định) và PARALLEL SAFE.
Tạo tạm bản sao doanh_thu_khach_hang_unsafe, đo xen kẽ 30 vòng mỗi cỡ, lấy trung vị, rồi xóa bản sao."""
import json
import statistics
import sys
import time

from ket_noi import KICH_THUOC, pg

FILE_OUT = sys.argv[1] if len(sys.argv) > 1 else "ket_qua_parallel_safe.json"

Q = ("SELECT * FROM {ham}('2025-06-01', '2025-07-01') WHERE tinh_thanh = 'Hà Nội' "
     "ORDER BY chi_tieu DESC, customer_id LIMIT 10")
kq = {}
for ten, n in KICH_THUOC:
    c = pg(f"fnlab_{ten}")
    cur = c.cursor()
    cur.execute("SELECT pg_get_functiondef('doanh_thu_khach_hang(date,date)'::regprocedure)")
    ddl = cur.fetchone()[0].replace("doanh_thu_khach_hang(", "doanh_thu_khach_hang_unsafe(", 1)
    ddl = ddl.replace(" PARALLEL SAFE", "")
    cur.execute(ddl)
    mau = {"safe": [], "unsafe": []}
    for ham in ("doanh_thu_khach_hang", "doanh_thu_khach_hang_unsafe"):
        cur.execute(Q.format(ham=ham)); cur.fetchall()          # làm nóng
    for i in range(30):
        for k, ham in (("safe", "doanh_thu_khach_hang"), ("unsafe", "doanh_thu_khach_hang_unsafe"))[:: 1 if i % 2 else -1]:
            t0 = time.perf_counter(); cur.execute(Q.format(ham=ham)); cur.fetchall()
            mau[k].append(round((time.perf_counter() - t0) * 1000, 2))
    cur.execute("EXPLAIN " + Q.format(ham="doanh_thu_khach_hang_unsafe"))
    song_song_unsafe = any("Gather" in r[0] for r in cur.fetchall())
    cur.execute("DROP FUNCTION doanh_thu_khach_hang_unsafe(date, date)")
    kq[ten] = {k: {"trung_vi_ms": round(statistics.median(v), 1), "tb_ms": round(statistics.mean(v), 1), "mau_ms": v}
               for k, v in mau.items()}
    kq[ten]["unsafe_co_gather"] = song_song_unsafe
    print(ten, "safe", kq[ten]["safe"]["trung_vi_ms"], "unsafe", kq[ten]["unsafe"]["trung_vi_ms"],
          "unsafe co Gather:", song_song_unsafe, flush=True)
    c.close()
json.dump(kq, open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)

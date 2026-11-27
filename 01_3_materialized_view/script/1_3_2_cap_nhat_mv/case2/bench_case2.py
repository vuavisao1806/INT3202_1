"""1.3.2 Case 2: nạp 20.000 đơn hàng theo lô kích thước k.

  A (làm mới toàn bộ): nạp dữ liệu khi KHÔNG có IMMV, sau đó REFRESH MATERIALIZED VIEW một lần.
  B (cập nhật tăng dần): nạp dữ liệu khi có IMMV, pg_ivm cập nhật view sau mỗi lệnh INSERT.

Ghi kết quả ra results_case2.json
"""
import json
import re
import statistics
import time

import psycopg2

KS = [1, 10, 100, 1000, 20000]
REPS = 2
SETUP = open("../03_ivm_setup.sql").read()
IMMV_SQL = re.search(r"(SELECT pgivm\.create_immv\('immv_dt', \$\$.*?\$\$\);)", SETUP, re.S).group(1)

conn = psycopg2.connect(host="127.0.0.1", user="postgres", password="pg", dbname="mvlab")
conn.autocommit = True
cur = conn.cursor()


def q(sql):
    cur.execute(sql)


def reset():
    q("DROP TABLE IF EXISTS immv_dt")
    q("DELETE FROM order_items WHERE order_id > 20000000")
    q("DELETE FROM orders WHERE order_id > 20000000")
    q("VACUUM ANALYZE orders")
    q("VACUUM ANALYZE order_items")


def timed_tx(sql):
    conn.autocommit = False
    t = time.perf_counter()
    cur.execute(sql)
    conn.commit()
    dt = time.perf_counter() - t
    conn.autocommit = True
    return dt


def check_immv():
    cur.execute("""SELECT count(*) FROM (
        (SELECT * FROM v_dt EXCEPT
         SELECT thang, danh_muc, tinh_thanh, so_dong_hang, so_luong, doanh_thu FROM immv_dt)
        UNION ALL
        (SELECT thang, danh_muc, tinh_thanh, so_dong_hang, so_luong, doanh_thu FROM immv_dt
         EXCEPT SELECT * FROM v_dt)) d""")
    return cur.fetchone()[0]


results = {"n_orders": 20000, "reps": REPS, "runs": []}
for rep in range(REPS):
    for k in KS:
        # ---- B: có IMMV
        reset()
        q(IMMV_SQL)
        q("ANALYZE immv_dt")
        q("CHECKPOINT")
        tb = timed_tx(f"CALL nap_theo_lo({k})")
        diff = check_immv()
        results["runs"].append({"rep": rep, "k": k, "strategy": "B_immv", "load_s": tb,
                                "total_s": tb, "immv_diff_rows": diff})
        print(f"rep{rep} k={k:6d} B  total={tb:8.2f}s  diff={diff}", flush=True)
        # ---- A: không có IMMV, nạp xong REFRESH một lần
        reset()
        q("CHECKPOINT")
        ta = timed_tx(f"CALL nap_theo_lo({k})")
        t = time.perf_counter()
        q("REFRESH MATERIALIZED VIEW mv_dt")
        tr = time.perf_counter() - t
        results["runs"].append({"rep": rep, "k": k, "strategy": "A_refresh", "load_s": ta,
                                "refresh_s": tr, "total_s": ta + tr})
        print(f"rep{rep} k={k:6d} A  load={ta:8.2f}s refresh={tr:6.2f}s total={ta+tr:8.2f}s", flush=True)

# tổng hợp theo trung bình các lần lặp
summary = {}
for r in results["runs"]:
    summary.setdefault(f'{r["strategy"]}_{r["k"]}', []).append(r["total_s"])
results["summary_mean_total_s"] = {k: statistics.mean(v) for k, v in summary.items()}
json.dump(results, open("results_case2.json", "w"), indent=2)
reset()
q("REFRESH MATERIALIZED VIEW mv_dt")
print("CASE2_DONE")

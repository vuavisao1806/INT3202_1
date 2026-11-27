"""1.3.1 Đo thời gian truy vấn View và Materialized View.

Mỗi truy vấn chạy 1 lần khởi động (bỏ qua) + N lần đo, lấy trung vị.
Kết quả ghi ra results_view_vs_mv.json.
Dùng: python3 bench_view_vs_mv.py [dbname] [so_lan]
"""
import json
import statistics
import sys
import time

import psycopg2

DB = sys.argv[1] if len(sys.argv) > 1 else "mvlab"
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 7

QUERIES = {
    "Q1_toan_bo_bao_cao":
        "SELECT * FROM {src} ORDER BY thang, danh_muc, tinh_thanh",
    "Q2_top5_danh_muc_2025":
        "SELECT danh_muc, sum(doanh_thu) AS dt FROM {src} "
        "WHERE thang >= DATE '2025-01-01' GROUP BY danh_muc ORDER BY dt DESC LIMIT 5",
    "Q3_mot_thang_mot_tinh":
        "SELECT * FROM {src} WHERE thang = DATE '2025-06-01' "
        "AND tinh_thanh = 'Hà Nội' ORDER BY doanh_thu DESC",
}
SOURCES = {"view": "v_doanh_thu_thang", "mv": "mv_doanh_thu_thang"}


def timed(cur, sql):
    t = time.perf_counter()
    cur.execute(sql)
    cur.fetchall()
    return (time.perf_counter() - t) * 1000


def explain(cur, sql):
    cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)
    plan = cur.fetchone()[0][0]
    p = plan["Plan"]
    return {
        "execution_ms": plan["Execution Time"],
        "planning_ms": plan["Planning Time"],
        "shared_hit": p.get("Shared Hit Blocks", 0),
        "shared_read": p.get("Shared Read Blocks", 0),
        "top_node": p["Node Type"],
    }


def main():
    conn = psycopg2.connect(host="127.0.0.1", user="postgres", password="pg", dbname=DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT version()")
    version = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM orders")
    n_orders = cur.fetchone()[0]

    out = {"db": DB, "version": version, "n_orders": n_orders, "runs": RUNS, "queries": {}}
    for qname, tmpl in QUERIES.items():
        out["queries"][qname] = {}
        for sname, src in SOURCES.items():
            sql = tmpl.format(src=src)
            timed(cur, sql)                       # khởi động, bỏ qua
            samples = [timed(cur, sql) for _ in range(RUNS)]
            out["queries"][qname][sname] = {
                "median_ms": statistics.median(samples),
                "min_ms": min(samples),
                "max_ms": max(samples),
                "samples_ms": samples,
                "explain": explain(cur, sql),
            }
            print(f"{qname:28s} {sname:4s} median={statistics.median(samples):10.2f} ms")

    # Chi phí làm mới MV
    refresh = [timed_exec(cur, "REFRESH MATERIALIZED VIEW mv_doanh_thu_thang") for _ in range(3)]
    out["refresh_ms"] = {"median_ms": statistics.median(refresh), "samples_ms": refresh}
    print(f"REFRESH median={statistics.median(refresh):.0f} ms")

    cur.execute("SELECT pg_total_relation_size('mv_doanh_thu_thang'), "
                "pg_total_relation_size('orders')+pg_total_relation_size('order_items')"
                "+pg_total_relation_size('products')+pg_total_relation_size('customers'), "
                "(SELECT count(*) FROM mv_doanh_thu_thang)")
    mv_size, base_size, mv_rows = cur.fetchone()
    out["sizes"] = {"mv_bytes": mv_size, "base_bytes": base_size, "mv_rows": mv_rows}

    with open(f"results_view_vs_mv_{DB}.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def timed_exec(cur, sql):
    t = time.perf_counter()
    cur.execute(sql)
    return (time.perf_counter() - t) * 1000


if __name__ == "__main__":
    main()

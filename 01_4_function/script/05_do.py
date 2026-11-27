"""Đo thời gian 2 truy vấn dùng lại logic "chi tiêu của từng khách hàng trong một kỳ".

Q1: top 10 khách hàng Hà Nội chi tiêu nhiều nhất tháng 6/2025 (dùng 1 lần, có lọc + sắp xếp)
Q2: khách quay lại cả tháng 5 và tháng 6/2025, 10 người tăng chi tiêu nhiều nhất (dùng 2 lần, JOIN)

Sáu cách viết:
  PG viết thẳng | PG hàm SQL | PG hàm PL/pgSQL | PG procedure + bảng tạm
  MySQL viết thẳng | MySQL procedure + bảng tạm
Mỗi (cỡ dữ liệu, truy vấn): chạy làm nóng 1 lần, sau đó N_LAN vòng; mỗi vòng chạy đủ các cách
theo thứ tự xoay vòng. Thời gian = từ lúc gửi câu lệnh đầu tiên đến khi nhận hết kết quả.
"""
import json
import statistics
import sys
import time

import pymysql

from ket_noi import KICH_THUOC, mysql, pg

N_LAN = int(sys.argv[1]) if len(sys.argv) > 1 else 10
CHON = sys.argv[2].split(",") if len(sys.argv) > 2 else ["Q1", "Q2"]   # vd: Q1
FILE_OUT = sys.argv[3] if len(sys.argv) > 3 else "ket_qua_do.json"
CHI_HE = sys.argv[4] if len(sys.argv) > 4 else None   # vd: pg -> chỉ đo các cách của PostgreSQL
TP = "Hà Nội"

CORE = """SELECT o.customer_id, c.city AS tinh_thanh, COUNT(DISTINCT o.order_id) AS so_don,
       SUM(oi.quantity * oi.unit_price) AS chi_tieu
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
JOIN customers c    ON c.customer_id = o.customer_id
WHERE o.status = 'completed' AND o.order_date >= '{tu}' AND o.order_date < '{den}'{them}
GROUP BY o.customer_id, c.city"""

T5 = ("2025-05-01", "2025-06-01")
T6 = ("2025-06-01", "2025-07-01")

Q1_LOC = f"WHERE tinh_thanh = '{TP}' ORDER BY chi_tieu DESC, customer_id LIMIT 10"
Q2_JOIN = ("SELECT b.customer_id, b.tinh_thanh, a.chi_tieu AS chi_tieu_t5, b.chi_tieu AS chi_tieu_t6\n"
           "FROM {a} a JOIN {b} b ON b.customer_id = a.customer_id\n"
           "ORDER BY b.chi_tieu - a.chi_tieu DESC, b.customer_id LIMIT 10")


def core(ky, them=""):
    return CORE.format(tu=ky[0], den=ky[1], them=them)


def bien_the():
    """Trả về {truy vấn: {cách: (hệ, [các câu lệnh])}}."""
    viet_thang_q1 = core(T6, f" AND c.city = '{TP}'") + "\nORDER BY chi_tieu DESC, customer_id LIMIT 10"
    viet_thang_q2 = (f"WITH t5 AS (\n{core(T5)}\n), t6 AS (\n{core(T6)}\n)\n"
                     + Q2_JOIN.format(a="t5", b="t6"))

    def fn(ten):
        return {
            "Q1": [f"SELECT * FROM {ten}('{T6[0]}', '{T6[1]}') {Q1_LOC}"],
            "Q2": [Q2_JOIN.format(a=f"{ten}('{T5[0]}', '{T5[1]}')", b=f"{ten}('{T6[0]}', '{T6[1]}')")],
        }

    def proc(call, drop):
        return {
            "Q1": [f"CALL {call}('{T6[0]}', '{T6[1]}')", f"SELECT * FROM tmp_dtkh {Q1_LOC}"],
            "Q2": [f"CALL {call}('{T5[0]}', '{T5[1]}')",
                   "ALTER TABLE tmp_dtkh RENAME TO tmp_t5",
                   f"CALL {call}('{T6[0]}', '{T6[1]}')",
                   Q2_JOIN.format(a="tmp_t5", b="tmp_dtkh"),
                   f"{drop} tmp_t5"],
        }

    sql_fn, plpgsql_fn = fn("doanh_thu_khach_hang"), fn("doanh_thu_khach_hang_plpgsql")
    pg_proc = proc("pr_doanh_thu_khach_hang", "DROP TABLE")
    my_proc = proc("sp_doanh_thu_khach_hang", "DROP TEMPORARY TABLE")
    out = {}
    for q, vt in (("Q1", viet_thang_q1), ("Q2", viet_thang_q2)):
        out[q] = {
            "pg_viet_thang": ("pg", [vt]),
            "pg_ham_sql": ("pg", sql_fn[q]),
            "pg_ham_plpgsql": ("pg", plpgsql_fn[q]),
            "pg_procedure_bang_tam": ("pg", pg_proc[q]),
            "mysql_viet_thang": ("mysql", [vt]),
            "mysql_procedure_bang_tam": ("mysql", my_proc[q]),
        }
    return out


def chay(conn, cau_lenh):
    cur = conn.cursor()
    t0 = time.perf_counter()
    rows = None
    for s in cau_lenh:
        cur.execute(s)
        if cur.description:
            rows = cur.fetchall()
        if isinstance(conn, pymysql.connections.Connection):  # bỏ qua result set phụ của CALL
            while cur.nextset():
                pass
    ms = (time.perf_counter() - t0) * 1000
    return ms, [(int(r[0]), int(r[-2]), int(r[-1])) if len(r) > 3 else (int(r[0]), int(r[-1])) for r in rows]


def ke_hoach(conn, sql):
    cur = conn.cursor()
    cur.execute("EXPLAIN " + sql)
    return [r[0] for r in cur.fetchall()]


def main():
    bt = bien_the()
    ket_qua = {"n_lan": N_LAN, "cau_lenh": {q: {k: v[1] for k, v in d.items()} for q, d in bt.items()},
               "kich_thuoc": {}}
    for ten, n_don in KICH_THUOC:
        db = f"fnlab_{ten}"
        conns = {"pg": pg(db)} if CHI_HE == "pg" else {"pg": pg(db), "mysql": mysql(db)}
        kq_db = {"n_don": n_don, "truy_van": {}}
        for q, ds in bt.items():
            if q not in CHON:
                continue
            cach = [k for k in ds if CHI_HE is None or ds[k][0] == CHI_HE]
            mau = {k: [] for k in cach}
            dap_an = {}
            for k in cach:  # làm nóng + lấy kết quả để đối chiếu
                he, cl = ds[k]
                _, dap_an[k] = chay(conns[he], cl)
            khop = all(dap_an[k] == dap_an["pg_viet_thang"] for k in cach)
            for vong in range(N_LAN):
                thu_tu = cach[vong % len(cach):] + cach[:vong % len(cach)]
                for k in thu_tu:
                    he, cl = ds[k]
                    ms, _ = chay(conns[he], cl)
                    mau[k].append(round(ms, 2))
            kq_q = {"ket_qua_khop": khop, "so_dong": len(dap_an["pg_viet_thang"]), "cach": {}}
            for k in cach:
                s = mau[k]
                kq_q["cach"][k] = {"tb_ms": round(statistics.mean(s), 1),
                                   "trung_vi_ms": round(statistics.median(s), 1),
                                   "do_lech_ms": round(statistics.stdev(s), 1) if len(s) > 1 else 0.0, "mau_ms": s}
                print(f"{db} {q} {k:26s} tb={statistics.mean(s):9.1f} ms  "
                      f"trung_vi={statistics.median(s):9.1f}  khop={khop}", flush=True)
            kq_db["truy_van"][q] = kq_q
        kq_db["ke_hoach_q1"] = {
            "pg_ham_sql": ke_hoach(conns["pg"], bt["Q1"]["pg_ham_sql"][1][0]),
            "pg_ham_plpgsql": ke_hoach(conns["pg"], bt["Q1"]["pg_ham_plpgsql"][1][0]),
        }
        ket_qua["kich_thuoc"][ten] = kq_db
        for c in conns.values():
            c.close()
    json.dump(ket_qua, open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    print("DA_LUU", FILE_OUT)


if __name__ == "__main__":
    main()

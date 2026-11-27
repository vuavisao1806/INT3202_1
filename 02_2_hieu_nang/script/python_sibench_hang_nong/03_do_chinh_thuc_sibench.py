"""Đo chính thức mục 2.2.1: tải SIBench chủ yếu đọc, PostgreSQL và MySQL ở REPEATABLE READ và SERIALIZABLE.

SIBench (Cahill 2008; Ports & Grittner 2012, mục 8.1): bảng N dòng (id, gia_tri).
  Transaction đọc: tìm id có gia_tri nhỏ nhất rồi tính tổng gia_tri (2 câu lệnh, cần nhìn cùng một trạng
  thái nên phải nằm trong một transaction; nếu chỉ 1 câu thì MySQL với autocommit sẽ đọc không khóa).
  Transaction ghi: tăng gia_tri của một dòng ngẫu nhiên.
Mỗi điểm đo: so_lan lần, mỗi lần thoi_gian giây (bỏ 3 giây làm nóng), bảng tạo lại trước mỗi lần, thứ tự 4
cấu hình xoay vòng giữa các lần. Khung đo và cách đếm lỗi/chờ khóa: khung_do.py.
Dùng: python 03_do_chinh_thuc_sibench.py [so_khach=8] [N=1000] [thoi_gian=30] [ty_le_doc=1,0.95,0.9,0.5]
      [so_lan=5] [file_json]
      python 03_do_chinh_thuc_sibench.py --tong-hop file_json   (in bảng trung vị)"""
import json
import statistics
import sys

import khung_do
import ket_noi

CAU_HINH = [("pg", "REPEATABLE READ"), ("pg", "SERIALIZABLE"), ("my", "REPEATABLE READ"), ("my", "SERIALIZABLE")]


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


def chon(rnd, ts):
    if rnd.random() < ts["ty_le_doc"]:
        return "doc", None
    return "ghi", rnd.randint(1, ts["N"])


def chay(cur, loai, k, ts):
    if loai == "doc":
        cur.execute("SELECT id FROM sibench ORDER BY gia_tri, id LIMIT 1")
        cur.fetchall()
        cur.execute("SELECT sum(gia_tri) FROM sibench")
        cur.fetchall()
    else:
        cur.execute("UPDATE sibench SET gia_tri = gia_tri + 1 WHERE id = %s", (k,))


def tong_hop(file_json):
    ds = json.load(open(file_json, encoding="utf8"))
    nhom = {}
    for r in ds:
        nhom.setdefault((r["tham_so"]["ty_le_doc"], r["he"], r["muc"]), []).append(r)
    tv = statistics.median
    bang = {}
    for (tl, he, muc), rs in sorted(nhom.items(), key=lambda x: (-x[0][0], x[0][1], x[0][2])):
        doc = [r["theo_loai"]["doc"] for r in rs if "doc" in r["theo_loai"]]
        ghi = [r["theo_loai"]["ghi"] for r in rs if "ghi" in r["theo_loai"]]
        loi = {}
        for r in rs:
            for k, v in r["loi"].items():
                loi.setdefault(k, []).append(v)
        d = {"so_lan": len(rs), "tps": tv([r["tps"] for r in rs]),
             "tps_min": min(r["tps"] for r in rs), "tps_max": max(r["tps"] for r in rs),
             "doc_p95": tv([x["p95"] for x in doc]) if doc else None,
             "ghi_p95": tv([x["p95"] for x in ghi]) if ghi else None,
             "thu_lai_1000": tv([r["thu_lai_tren_1000_commit"] for r in rs]),
             "loi_tb_moi_lan": {k: round(sum(v) / len(rs), 1) for k, v in loi.items()},
             "phien_cho_tb": tv([r["phien_cho_khoa_tb"] for r in rs])}
        if he == "my":
            d["cho_lan"] = tv([r["may_chu"].get("Innodb_row_lock_waits", 0) for r in rs])
            d["cho_ms"] = tv([r["may_chu"].get("Innodb_row_lock_time", 0) for r in rs])
            d["deadlock"] = tv([r["may_chu"].get("lock_deadlocks", 0) for r in rs])
        bang[(tl, he, muc)] = d
        print(f"đọc {tl:.2f} {he} {muc:15s} n={d['so_lan']} tps {d['tps']:8.1f} [{d['tps_min']}-{d['tps_max']}] "
              f"| đọc p95 {d['doc_p95']} | ghi p95 {d['ghi_p95']} | chạy lại/1000 {d['thu_lai_1000']} "
              f"{d['loi_tb_moi_lan']} | phiên chờ tb {d['phien_cho_tb']}"
              + (f" | chờ {d['cho_lan']} lần {d['cho_ms']} ms deadlock {d['deadlock']}" if he == "my" else ""))
    print("--- SERIALIZABLE so với REPEATABLE READ (trung vị tps):")
    for tl in sorted({k[0] for k in bang}, reverse=True):
        dong = []
        for he in ("pg", "my"):
            rr, se = bang.get((tl, he, "REPEATABLE READ")), bang.get((tl, he, "SERIALIZABLE"))
            if rr and se:
                dong.append(f"{he} {100 * (se['tps'] / rr['tps'] - 1):+.1f}%")
        print(f"đọc {tl:.2f}: " + ", ".join(dong))
    return bang


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
    if len(sys.argv) > 2 and sys.argv[1] == "--tong-hop":
        tong_hop(sys.argv[2])
        sys.exit()
    so_khach = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    thoi_gian = float(sys.argv[3]) if len(sys.argv) > 3 else 30
    ds_ty_le = [float(x) for x in (sys.argv[4] if len(sys.argv) > 4 else "1,0.95,0.9,0.5").split(",")]
    so_lan = int(sys.argv[5]) if len(sys.argv) > 5 else 5
    file_out = sys.argv[6] if len(sys.argv) > 6 else "ket_qua_chinh_thuc_sibench.json"
    ket_noi.tao_csdl()
    tat_ca = []
    for lan in range(so_lan):
        for i, ty_le in enumerate(ds_ty_le):
            xoay = (lan + i) % len(CAU_HINH)
            for he, muc in CAU_HINH[xoay:] + CAU_HINH[:xoay]:
                tao_bang(he, n)
                ts = {"ty_le_doc": ty_le, "N": n}
                r = khung_do.mot_lan_do(he, muc, so_khach, chon, chay, ts, thoi_gian, seed0=lan)
                r["lan"] = lan
                tat_ca.append(r)
                print(khung_do.dong_tom_tat(r, f"[lần {lan + 1}/{so_lan}] đọc {ty_le:.2f}"))
                json.dump(tat_ca, open(file_out, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    print("=== TỔNG HỢP")
    tong_hop(file_out)

"""Đo thử case "hàng nóng" cho mục 2.2.2 (case có lợi cho locking).

Bảng san_pham có 10.000 sản phẩm, tồn kho rất lớn. Mỗi transaction mua 1 sản phẩm: đọc tồn kho, nếu còn
thì trừ 1 và ghi một dòng đơn hàng. Hai mức tranh chấp: "nong" (mọi khách mua cùng 1 sản phẩm) và
"phan_tan" (chọn ngẫu nhiên trong 10.000 sản phẩm, gần như không đụng nhau). Hai kiểu đọc: SELECT thường
và SELECT ... FOR UPDATE (khóa dòng ngay khi đọc, cách viết quen thuộc khi trừ kho).
Dùng: python 04_thu_hang_nong.py [so_khach=8] [thoi_gian=15] [so_lan=1] [muc=SERIALIZABLE,...] [file_json]"""
import json
import sys

import khung_do
import ket_noi

TONG_SP = 10000


def tao_du_lieu(he):
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    cur.execute("DROP TABLE IF EXISTS don_hang")
    cur.execute("DROP TABLE IF EXISTS san_pham")
    cur.execute("CREATE TABLE san_pham (id int PRIMARY KEY, ton_kho int NOT NULL)")
    if he == "pg":
        cur.execute("CREATE TABLE don_hang (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                    "san_pham_id int NOT NULL, so_luong int NOT NULL)")
        cur.execute(f"INSERT INTO san_pham SELECT g, 1000000000 FROM generate_series(1, {TONG_SP}) g")
        cur.execute("VACUUM ANALYZE san_pham")
    else:
        cur.execute("CREATE TABLE don_hang (id bigint AUTO_INCREMENT PRIMARY KEY, "
                    "san_pham_id int NOT NULL, so_luong int NOT NULL)")
        cur.executemany("INSERT INTO san_pham VALUES (%s, 1000000000)", [(i,) for i in range(1, TONG_SP + 1)])
        cur.execute("ANALYZE TABLE san_pham")
        cur.fetchall()
    c.close()


def chon(rnd, ts):
    return "mua", (1 if ts["tranh_chap"] == "nong" else rnd.randint(1, TONG_SP))


def chay(cur, loai, p, ts):
    khoa = " FOR UPDATE" if ts["kieu_doc"] == "for_update" else ""
    cur.execute(f"SELECT ton_kho FROM san_pham WHERE id = %s{khoa}", (p,))
    if cur.fetchone()[0] > 0:
        cur.execute("UPDATE san_pham SET ton_kho = ton_kho - 1 WHERE id = %s", (p,))
        cur.execute("INSERT INTO don_hang (san_pham_id, so_luong) VALUES (%s, 1)", (p,))


def tong_hop(file_json):
    import statistics
    ds = json.load(open(file_json, encoding="utf8"))
    nhom = {}
    for r in ds:
        nhom.setdefault((r["tham_so"]["tranh_chap"], r["tham_so"]["kieu_doc"], r["he"], r["muc"]), []).append(r)
    tv = statistics.median
    for (tc, kd, he, muc), rs in sorted(nhom.items()):
        m = [r["theo_loai"]["mua"] for r in rs]
        loi = {}
        for r in rs:
            for k, v in r["loi"].items():
                loi[k] = loi.get(k, 0) + v
        print(f"{tc:8s} {kd:10s} {he} {muc:12s} n={len(rs)} tps {tv([r['tps'] for r in rs]):7.1f} "
              f"[{min(r['tps'] for r in rs)}-{max(r['tps'] for r in rs)}] | p50 {tv([x['p50'] for x in m])} "
              f"p95 {tv([x['p95'] for x in m])} p99 {tv([x['p99'] for x in m])} max {tv([x['max'] for x in m])} ms "
              f"| chạy lại/1000 {tv([r['thu_lai_tren_1000_commit'] for r in rs])} tổng lỗi {loi} "
              f"| khách ít nhất {tv([r['commit_moi_khach'][0] for r in rs])} nhiều nhất "
              f"{tv([r['commit_moi_khach'][-1] for r in rs])} | số lần khách 0 commit "
              f"{sum(r['commit_moi_khach'].count(0) for r in rs)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
    if len(sys.argv) > 2 and sys.argv[1] == "--tong-hop":
        tong_hop(sys.argv[2])
        sys.exit()
    so_khach = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    thoi_gian = float(sys.argv[2]) if len(sys.argv) > 2 else 15
    so_lan = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    ds_muc = (sys.argv[4] if len(sys.argv) > 4 else "SERIALIZABLE").split(",")
    file_out = sys.argv[5] if len(sys.argv) > 5 else "ket_qua_thu_hang_nong.json"
    ket_noi.tao_csdl()
    tat_ca = []
    for lan in range(so_lan):
        for kieu_doc in ["thuong", "for_update"]:
            for tranh_chap in ["phan_tan", "nong"]:
                for he in ["pg", "my"]:
                    for muc in ds_muc:
                        tao_du_lieu(he)
                        ts = {"kieu_doc": kieu_doc, "tranh_chap": tranh_chap}
                        r = khung_do.mot_lan_do(he, muc, so_khach, chon, chay, ts, thoi_gian, seed0=lan)
                        r["lan"] = lan
                        tat_ca.append(r)
                        print(khung_do.dong_tom_tat(r, f"[{lan}] {kieu_doc:10s} {tranh_chap:8s}"))
                        json.dump(tat_ca, open(file_out, "w", encoding="utf8"), ensure_ascii=False, indent=1)

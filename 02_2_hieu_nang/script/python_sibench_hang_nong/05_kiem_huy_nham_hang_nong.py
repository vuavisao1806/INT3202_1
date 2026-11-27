"""Kiểm cơ chế hủy nhầm ở case phân tán: bảng san_pham với fillfactor 100 (mặc định) và 50.
fillfactor 50 để chỗ trống trong trang nên lần sửa là HOT, không thêm mục mới vào chỉ mục."""
import importlib, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf8")
import ket_noi, khung_do
m = importlib.import_module("04_thu_hang_nong")
if __name__ == "__main__":
    for ff in (100, 50):
        c = ket_noi.pg(); cur = c.cursor()
        cur.execute("DROP TABLE IF EXISTS don_hang"); cur.execute("DROP TABLE IF EXISTS san_pham")
        cur.execute(f"CREATE TABLE san_pham (id int PRIMARY KEY, ton_kho int NOT NULL) WITH (fillfactor = {ff})")
        cur.execute("CREATE TABLE don_hang (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, san_pham_id int NOT NULL, so_luong int NOT NULL)")
        cur.execute("INSERT INTO san_pham SELECT g, 1000000000 FROM generate_series(1, 10000) g"); cur.execute("VACUUM ANALYZE san_pham")
        cur.execute("SELECT pg_stat_reset_single_table_counters('san_pham'::regclass)")
        r = khung_do.mot_lan_do("pg", "SERIALIZABLE", 8, m.chon, m.chay, {"kieu_doc": "thuong", "tranh_chap": "phan_tan"}, 15)
        cur.execute("SELECT n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname='san_pham'")
        print(f"fillfactor {ff}: {r['tps']} tx/s, chạy lại/1000 {r['thu_lai_tren_1000_commit']} {r['loi']} | upd/hot {cur.fetchone()}")
        c.close()

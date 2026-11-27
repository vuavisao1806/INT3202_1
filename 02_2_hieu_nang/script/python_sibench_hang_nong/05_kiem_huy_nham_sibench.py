"""SIBench 50% đọc, PG SERIALIZABLE: fillfactor 100 vs 50, xem lần hủy SSI có biến mất khi mọi lần sửa là HOT."""
import importlib, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf8")
import ket_noi, khung_do
m = importlib.import_module("03_do_chinh_thuc_sibench")
if __name__ == "__main__":
    for ff in (100, 50):
        c = ket_noi.pg(); cur = c.cursor()
        cur.execute("DROP TABLE IF EXISTS sibench")
        cur.execute(f"CREATE TABLE sibench (id int PRIMARY KEY, gia_tri int NOT NULL) WITH (fillfactor = {ff})")
        cur.execute("INSERT INTO sibench SELECT g, 0 FROM generate_series(1, 1000) g"); cur.execute("VACUUM ANALYZE sibench")
        cur.execute("SELECT pg_stat_reset_single_table_counters('sibench'::regclass)")
        r = khung_do.mot_lan_do("pg", "SERIALIZABLE", 8, m.chon, m.chay, {"ty_le_doc": 0.5, "N": 1000}, 15)
        cur.execute("SELECT n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname='sibench'")
        print(f"fillfactor {ff}: {r['tps']} tx/s, chạy lại/1000 {r['thu_lai_tren_1000_commit']} {r['loi']} | upd/hot {cur.fetchone()}")
        c.close()

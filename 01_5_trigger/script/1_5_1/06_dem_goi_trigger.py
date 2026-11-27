"""Đếm số lần trigger chạy khi chạy tác vụ B_dong_bo trên trglab.don_hang (1 triệu đơn), mỗi lần trong
một transaction rồi ROLLBACK. PG: pg_stat_get_xact_function_calls; MySQL: trigger đếm bằng biến @dem.
Chạy từ thư mục script/1_5_1."""
import sys

sys.path.insert(0, ".")
import bien_the  # noqa: E402
import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8")
SQL_PG = bien_the.TAC_VU["B_dong_bo"]["pg"]
SQL_MY = bien_the.TAC_VU["B_dong_bo"]["my"]

c = ket_noi.pg()
cur = c.cursor()
for cach, ham in (("pg_when", "ghi_lich_su"), ("pg_kiem_tra", "ghi_lich_su_kiem_tra")):
    cur.execute(bien_the.PG[cach])
    cur.execute("BEGIN")
    cur.execute("SET LOCAL track_functions = 'pl'")
    cur.execute(SQL_PG)
    so_dong = cur.rowcount
    cur.execute(f"SELECT pg_stat_get_xact_function_calls('{ham}'::regproc)")
    goi = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM lich_su_trang_thai")
    nk = cur.fetchone()[0]
    cur.execute("ROLLBACK")
    cur.execute("VACUUM don_hang")
    print(f"PG {cach}: câu lệnh báo {so_dong} dòng, hàm trigger được gọi {goi} lần, ghi {nk} dòng lịch sử")
cur.execute(bien_the.PG_DON)
cur.execute("SELECT count(*) FROM pg_trigger WHERE tgrelid = 'don_hang'::regclass AND NOT tgisinternal")
print("PG còn trigger trên don_hang:", cur.fetchone()[0])

m = ket_noi.mysql()
cur = m.cursor()
cur.execute("DROP TRIGGER IF EXISTS kt_dem")
cur.execute("CREATE TRIGGER kt_dem AFTER UPDATE ON don_hang FOR EACH ROW SET @dem = @dem + 1")
cur.execute("SET @dem = 0")
cur.execute("BEGIN")
cur.execute(SQL_MY)
so_dong = cur.rowcount
cur.execute("SELECT @dem")
dem = cur.fetchone()[0]
cur.execute("ROLLBACK")
cur.execute("DROP TRIGGER kt_dem")
print(f"MySQL: câu lệnh báo {so_dong} dòng thực sự đổi, thân trigger chạy {dem} lần")
cur.execute("SELECT count(*) FROM information_schema.triggers WHERE event_object_schema = 'trglab'")
print("MySQL còn trigger trong trglab:", cur.fetchone()[0])

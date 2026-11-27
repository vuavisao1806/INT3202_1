"""Thử xóa cột status khi trigger lịch sử trạng thái (đúng như case 1.5.1) đang dùng cột này.
Chạy trên CSDL nhỏ trgkt của hai hệ, từ thư mục script/1_5_1."""
import sys

sys.path.insert(0, ".")
import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8")


def thu(cur, sql):
    try:
        cur.execute(sql)
        return "OK"
    except Exception as e:  # noqa: BLE001
        return "LỖI: " + str(e).strip().splitlines()[0][:160]


p = ket_noi.pg("trgkt").cursor()
p.execute("""DROP TABLE IF EXISTS kt_don CASCADE; DROP TABLE IF EXISTS kt_ls;
DROP FUNCTION IF EXISTS kt_ghi_lich_su();
CREATE TABLE kt_don (order_id bigint PRIMARY KEY, order_date timestamp, status text);
CREATE TABLE kt_ls (order_id bigint, trang_thai_cu text, trang_thai_moi text);
INSERT INTO kt_don VALUES (1, '2025-01-01', 'completed'), (2, '2025-01-02', 'completed');
CREATE FUNCTION kt_ghi_lich_su() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO kt_ls (order_id, trang_thai_cu, trang_thai_moi)
  VALUES (NEW.order_id, OLD.status, NEW.status);
  RETURN NULL;
END $$;
CREATE TRIGGER trg_lich_su AFTER UPDATE OF status ON kt_don
FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION kt_ghi_lich_su();""")
print("PG  DROP COLUMN status:", thu(p, "ALTER TABLE kt_don DROP COLUMN status"))
print("PG  UPDATE order_date sau đó:", thu(p, "UPDATE kt_don SET order_date = order_date + interval '7 hours'"))
p.execute("DROP TABLE kt_don CASCADE; DROP TABLE kt_ls; DROP FUNCTION kt_ghi_lich_su()")

m = ket_noi.mysql("trgkt").cursor()
m.execute("DROP TABLE IF EXISTS kt_don, kt_ls")
m.execute("CREATE TABLE kt_don (order_id bigint PRIMARY KEY, order_date datetime(6), status varchar(20))")
m.execute("CREATE TABLE kt_ls (order_id bigint, trang_thai_cu varchar(20), trang_thai_moi varchar(20))")
m.execute("INSERT INTO kt_don VALUES (1, '2025-01-01', 'completed'), (2, '2025-01-02', 'completed')")
m.execute("""CREATE TRIGGER trg_lich_su AFTER UPDATE ON kt_don FOR EACH ROW
BEGIN
  IF NOT (NEW.status <=> OLD.status) THEN
    INSERT INTO kt_ls (order_id, trang_thai_cu, trang_thai_moi)
    VALUES (NEW.order_id, OLD.status, NEW.status);
  END IF;
END""")
print("MY  DROP COLUMN status:", thu(m, "ALTER TABLE kt_don DROP COLUMN status"))
print("MY  UPDATE order_date sau đó:", thu(m, "UPDATE kt_don SET order_date = order_date + INTERVAL 7 HOUR"))
m.execute("DROP TABLE kt_don, kt_ls")

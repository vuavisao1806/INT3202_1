"""Các cách đặt trigger ghi lịch sử trạng thái đơn hàng, và hai tác vụ cập nhật dùng để đo.

PostgreSQL
  pg_khong     : không có trigger (đối chứng)
  pg_kiem_tra  : trigger chạy với mọi lần UPDATE, thân hàm tự kiểm tra status có đổi không
                 (cùng cách MySQL buộc phải viết)
  pg_when      : trigger chỉ gắn với cột status (UPDATE OF status) và có điều kiện WHEN, nên hàm
                 chỉ được gọi khi status thực sự đổi
MySQL
  my_khong     : không có trigger (đối chứng)
  my_kiem_tra  : trigger AFTER UPDATE, thân trigger tự kiểm tra (MySQL không có UPDATE OF / WHEN)
"""

PG_DON = """
DROP TRIGGER IF EXISTS trg_lich_su ON don_hang;
DROP FUNCTION IF EXISTS ghi_lich_su_kiem_tra();
DROP FUNCTION IF EXISTS ghi_lich_su();
"""

PG = {
    "pg_khong": PG_DON,
    "pg_kiem_tra": PG_DON + """
CREATE FUNCTION ghi_lich_su_kiem_tra() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status IS DISTINCT FROM OLD.status THEN
    INSERT INTO lich_su_trang_thai (order_id, trang_thai_cu, trang_thai_moi)
    VALUES (NEW.order_id, OLD.status, NEW.status);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER trg_lich_su AFTER UPDATE ON don_hang
FOR EACH ROW EXECUTE FUNCTION ghi_lich_su_kiem_tra();
""",
    "pg_when": PG_DON + """
CREATE FUNCTION ghi_lich_su() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO lich_su_trang_thai (order_id, trang_thai_cu, trang_thai_moi)
  VALUES (NEW.order_id, OLD.status, NEW.status);
  RETURN NULL;
END $$;
CREATE TRIGGER trg_lich_su AFTER UPDATE OF status ON don_hang
FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION ghi_lich_su();
""",
}

MY_DON = ["DROP TRIGGER IF EXISTS trg_lich_su"]

MY = {
    "my_khong": MY_DON,
    "my_kiem_tra": MY_DON + ["""
CREATE TRIGGER trg_lich_su AFTER UPDATE ON don_hang
FOR EACH ROW
BEGIN
  IF NOT (NEW.status <=> OLD.status) THEN
    INSERT INTO lich_su_trang_thai (order_id, trang_thai_cu, trang_thai_moi)
    VALUES (NEW.order_id, OLD.status, NEW.status);
  END IF;
END"""],
}

# Tác vụ A: sửa lệch múi giờ của toàn bộ đơn, không đụng tới cột status (không có lịch sử nào cần ghi).
# Tác vụ B: đồng bộ trạng thái từ hệ thống đối soát; câu lệnh gán lại status cho mọi đơn nhưng chỉ
#           khoảng 4,5% đơn thực sự đổi (completed -> returned).
TAC_VU = {
    "A_mui_gio": {
        "pg": "UPDATE don_hang SET order_date = order_date + interval '7 hours'",
        "my": "UPDATE don_hang SET order_date = order_date + INTERVAL 7 HOUR",
    },
    "B_dong_bo": {
        "pg": "UPDATE don_hang SET status = CASE WHEN order_id % 20 = 0 AND status = 'completed' "
              "THEN 'returned' ELSE status END",
        "my": "UPDATE don_hang SET status = CASE WHEN order_id % 20 = 0 AND status = 'completed' "
              "THEN 'returned' ELSE status END",
    },
}

"""Mục 1.5.2: trigger mức dòng và trigger mức câu lệnh cùng ghi lịch sử đổi trạng thái đơn hàng
(bảng trglab.don_hang, 1 triệu đơn, tạo bằng script/1_5_1/01_tao_du_lieu.py).

  khong        : không có trigger (đối chứng)
  muc_dong     : FOR EACH ROW, chỉ gắn với cột status và có điều kiện WHEN (cách tốt nhất ở mục 1.5.1)
  muc_cau_lenh : FOR EACH STATEMENT với transition table (REFERENCING OLD TABLE / NEW TABLE), một câu
                 INSERT ... SELECT ghi mọi đơn đổi trạng thái. Transition table không cho kèm danh sách
                 cột, và WHEN của trigger mức câu lệnh không xét được giá trị từng dòng.
"""

DON = """
DROP TRIGGER IF EXISTS trg_lich_su ON don_hang;
DROP FUNCTION IF EXISTS ghi_lich_su();
DROP FUNCTION IF EXISTS ghi_lich_su_cau_lenh();
"""

CACH = {
    "khong": DON,
    "muc_dong": DON + """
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
    "muc_cau_lenh": DON + """
CREATE FUNCTION ghi_lich_su_cau_lenh() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO lich_su_trang_thai (order_id, trang_thai_cu, trang_thai_moi)
  SELECT m.order_id, c.status, m.status
  FROM moi m JOIN cu c ON c.order_id = m.order_id
  WHERE c.status IS DISTINCT FROM m.status;
  RETURN NULL;
END $$;
CREATE TRIGGER trg_lich_su AFTER UPDATE ON don_hang
REFERENCING OLD TABLE AS cu NEW TABLE AS moi
FOR EACH STATEMENT EXECUTE FUNCTION ghi_lich_su_cau_lenh();
""",
}

# Tác vụ 1: đóng sổ năm 2024, chuyển mọi đơn hoàn tất của năm 2024 sang 'archived'
#           (451.377 đơn, đơn nào cũng đổi và cũng phải ghi lịch sử).
# Tác vụ 2: đối soát định kỳ, gán lại trạng thái cho cả 1 triệu đơn nhưng chỉ 45.002 đơn thực sự đổi
#           (cùng câu lệnh với tác vụ B của mục 1.5.1).
TAC_VU = {
    "dong_so_2024": "UPDATE don_hang SET status = 'archived' "
                    "WHERE status = 'completed' AND order_date < '2025-01-01'",
    "doi_soat": "UPDATE don_hang SET status = CASE WHEN order_id % 20 = 0 AND status = 'completed' "
                "THEN 'returned' ELSE status END",
}

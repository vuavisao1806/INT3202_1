-- =====================================================================
-- 1.4  Phiên bản MySQL. Stored function của MySQL chỉ trả về một giá trị vô hướng,
-- nên logic trả về nhiều dòng phải viết thành procedure ghi vào bảng tạm.
-- Chạy trong từng CSDL fnlab_s05 / fnlab_s1 / fnlab_s2 (client mysql cần DELIMITER).
-- =====================================================================
DROP PROCEDURE IF EXISTS sp_doanh_thu_khach_hang;

DELIMITER //
CREATE PROCEDURE sp_doanh_thu_khach_hang(IN p_tu DATE, IN p_den DATE)
READS SQL DATA
BEGIN
  DROP TEMPORARY TABLE IF EXISTS tmp_dtkh;
  CREATE TEMPORARY TABLE tmp_dtkh AS
  SELECT o.customer_id, c.city AS tinh_thanh, COUNT(DISTINCT o.order_id) AS so_don,
         SUM(oi.quantity * oi.unit_price) AS chi_tieu
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN customers c    ON c.customer_id = o.customer_id
  WHERE o.status = 'completed'
    AND o.order_date >= p_tu AND o.order_date < p_den
  GROUP BY o.customer_id, c.city;
END //
DELIMITER ;

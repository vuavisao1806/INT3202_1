-- =====================================================================
-- 1.4  Ba cách đóng gói cùng một logic "chi tiêu của từng khách hàng trong một kỳ"
-- Chạy trong từng CSDL fnlab_s05 / fnlab_s1 / fnlab_s2
-- =====================================================================

-- (1) Hàm viết bằng SQL, trả về cả một bảng. STABLE + LANGUAGE sql nên có thể được inline.
CREATE OR REPLACE FUNCTION doanh_thu_khach_hang(p_tu date, p_den date)
RETURNS TABLE (customer_id int, tinh_thanh text, so_don bigint, chi_tieu numeric)
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
  SELECT o.customer_id, c.city, count(DISTINCT o.order_id), sum(oi.quantity * oi.unit_price)
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN customers c    ON c.customer_id = o.customer_id
  WHERE o.status = 'completed'
    AND o.order_date >= p_tu AND o.order_date < p_den
  GROUP BY o.customer_id, c.city
$$;

-- (2) Cùng logic, viết bằng PL/pgSQL (RETURN QUERY): không được inline.
CREATE OR REPLACE FUNCTION doanh_thu_khach_hang_plpgsql(p_tu date, p_den date)
RETURNS TABLE (customer_id int, tinh_thanh text, so_don bigint, chi_tieu numeric)
LANGUAGE plpgsql STABLE PARALLEL SAFE
AS $$
BEGIN
  RETURN QUERY
  SELECT o.customer_id, c.city, count(DISTINCT o.order_id), sum(oi.quantity * oi.unit_price)
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN customers c    ON c.customer_id = o.customer_id
  WHERE o.status = 'completed'
    AND o.order_date >= p_tu AND o.order_date < p_den
  GROUP BY o.customer_id, c.city;
END
$$;

-- (3) Procedure ghi kết quả vào bảng tạm: cách làm bắt buộc ở MySQL, viết lại trong PostgreSQL.
CREATE OR REPLACE PROCEDURE pr_doanh_thu_khach_hang(p_tu date, p_den date)
LANGUAGE plpgsql
AS $$
BEGIN
  DROP TABLE IF EXISTS tmp_dtkh;
  CREATE TEMP TABLE tmp_dtkh AS
  SELECT o.customer_id, c.city AS tinh_thanh, count(DISTINCT o.order_id) AS so_don,
         sum(oi.quantity * oi.unit_price) AS chi_tieu
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN customers c    ON c.customer_id = o.customer_id
  WHERE o.status = 'completed'
    AND o.order_date >= p_tu AND o.order_date < p_den
  GROUP BY o.customer_id, c.city;
END
$$;

-- =====================================================================
-- 1.3.2  Chuẩn bị: cùng một truy vấn tổng hợp cho 3 đối tượng
--   v_dt    : View thường (luôn đúng, dùng để đối chiếu)
--   mv_dt   : Materialized View, làm mới toàn bộ bằng REFRESH  (chiến lược A)
--   immv_dt : IMMV của pg_ivm, cập nhật tăng dần ngay trong giao dịch ghi (chiến lược B)
-- pg_ivm không hỗ trợ count(DISTINCT) nên đếm số dòng hàng bằng count(*)
-- =====================================================================
\set ON_ERROR_STOP on
CREATE EXTENSION IF NOT EXISTS pg_ivm;

DROP TABLE IF EXISTS immv_dt;
DROP MATERIALIZED VIEW IF EXISTS mv_dt;
DROP VIEW IF EXISTS v_dt;

CREATE VIEW v_dt AS
SELECT date_trunc('month', o.order_date)::date AS thang,
       p.category                              AS danh_muc,
       c.city                                  AS tinh_thanh,
       count(*)                                AS so_dong_hang,
       sum(oi.quantity)                        AS so_luong,
       sum(oi.quantity * oi.unit_price)        AS doanh_thu
FROM order_items oi
JOIN orders    o ON o.order_id    = oi.order_id
JOIN products  p ON p.product_id  = oi.product_id
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.status = 'completed'
GROUP BY date_trunc('month', o.order_date)::date, p.category, c.city;

\timing on
-- Chiến lược A: Materialized View thường
CREATE MATERIALIZED VIEW mv_dt AS SELECT * FROM v_dt;
CREATE UNIQUE INDEX ON mv_dt (thang, danh_muc, tinh_thanh);

-- Chiến lược B: IMMV (pg_ivm tự tạo chỉ mục UNIQUE trên các cột GROUP BY và trigger trên bảng gốc)
SELECT pgivm.create_immv('immv_dt', $$
SELECT date_trunc('month', o.order_date)::date AS thang,
       p.category                              AS danh_muc,
       c.city                                  AS tinh_thanh,
       count(*)                                AS so_dong_hang,
       sum(oi.quantity)                        AS so_luong,
       sum(oi.quantity * oi.unit_price)        AS doanh_thu
FROM order_items oi
JOIN orders    o ON o.order_id    = oi.order_id
JOIN products  p ON p.product_id  = oi.product_id
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.status = 'completed'
GROUP BY date_trunc('month', o.order_date)::date, p.category, c.city
$$);
\timing off

ANALYZE mv_dt;
ANALYZE immv_dt;

-- Dãy số cho đơn hàng mới (tách khỏi 2 triệu đơn gốc để dễ dọn dẹp)
DROP SEQUENCE IF EXISTS new_order_seq;
CREATE SEQUENCE new_order_seq START 10000001;

SELECT (SELECT count(*) FROM mv_dt) AS dong_mv, (SELECT count(*) FROM immv_dt) AS dong_immv;
SELECT tgname, tgrelid::regclass FROM pg_trigger WHERE tgname LIKE 'IVM%' ORDER BY 2, 1;

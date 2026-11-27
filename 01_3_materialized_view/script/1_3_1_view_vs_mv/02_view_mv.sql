-- =====================================================================
-- 1.3.1  View và Materialized View cho báo cáo doanh thu theo tháng
-- =====================================================================
\set ON_ERROR_STOP on
DROP MATERIALIZED VIEW IF EXISTS mv_doanh_thu_thang;
DROP VIEW IF EXISTS v_doanh_thu_thang;

-- Truy vấn báo cáo: doanh thu theo tháng, danh mục, tỉnh/thành
-- (chỉ tính đơn đã hoàn thành)
CREATE VIEW v_doanh_thu_thang AS
SELECT date_trunc('month', o.order_date)::date AS thang,
       p.category                              AS danh_muc,
       c.city                                  AS tinh_thanh,
       count(DISTINCT o.order_id)              AS so_don,
       sum(oi.quantity)                        AS so_luong,
       sum(oi.quantity * oi.unit_price)        AS doanh_thu
FROM order_items oi
JOIN orders    o USING (order_id)
JOIN products  p USING (product_id)
JOIN customers c USING (customer_id)
WHERE o.status = 'completed'
GROUP BY 1, 2, 3;

-- Cùng truy vấn, nhưng lưu sẵn kết quả
\timing on
CREATE MATERIALIZED VIEW mv_doanh_thu_thang AS
SELECT * FROM v_doanh_thu_thang;
\timing off

CREATE UNIQUE INDEX ON mv_doanh_thu_thang (thang, danh_muc, tinh_thanh);
ANALYZE mv_doanh_thu_thang;

SELECT count(*) AS so_dong_mv FROM mv_doanh_thu_thang;
SELECT pg_size_pretty(pg_total_relation_size('mv_doanh_thu_thang')) AS kich_thuoc_mv,
       pg_size_pretty(pg_total_relation_size('orders') + pg_total_relation_size('order_items')
                      + pg_total_relation_size('products') + pg_total_relation_size('customers'))
                                                                   AS kich_thuoc_bang_goc;

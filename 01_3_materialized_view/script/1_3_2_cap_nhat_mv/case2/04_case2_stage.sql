-- =====================================================================
-- 1.3.2 Case 2: chuẩn bị dữ liệu cần nạp hàng loạt (bảng tạm chứa sẵn)
-- 20.000 đơn hàng mới của tháng 11/2026, mỗi đơn 1-5 dòng hàng
-- =====================================================================
\set ON_ERROR_STOP on
SELECT setseed(0.2026);
DROP TABLE IF EXISTS stage_items, stage_orders;

CREATE TABLE stage_orders AS
SELECT 20000000 + i                                          AS order_id,
       1 + floor(random() * 200000)::int                     AS customer_id,
       timestamp '2026-11-01' + random() * interval '21 days' AS order_date,
       'completed'::text                                     AS status
FROM generate_series(1, 20000) AS i;

CREATE TABLE stage_items AS
SELECT x.order_id, x.line_no, x.product_id, 1 + floor(random() * 3)::int AS quantity, p.unit_price
FROM (
    SELECT s.order_id, g.line_no, 1 + floor(5000 * power(random(), 2))::int AS product_id
    FROM stage_orders s
    CROSS JOIN LATERAL generate_series(1, 1 + floor(random() * 5)::int + (s.order_id * 0)::int) AS g(line_no)
) x
JOIN products p USING (product_id);

CREATE INDEX ON stage_orders (order_id);
CREATE INDEX ON stage_items (order_id);
ANALYZE stage_orders;
ANALYZE stage_items;

-- Thủ tục nạp: mỗi lô gồm k đơn hàng = 2 lệnh INSERT (orders rồi order_items)
CREATE OR REPLACE PROCEDURE nap_theo_lo(k int)
LANGUAGE plpgsql AS $$
DECLARE lo bigint;
BEGIN
  FOR lo IN SELECT generate_series(20000001, 20020000, k) LOOP
    INSERT INTO orders      SELECT * FROM stage_orders WHERE order_id BETWEEN lo AND lo + k - 1;
    INSERT INTO order_items SELECT * FROM stage_items  WHERE order_id BETWEEN lo AND lo + k - 1;
  END LOOP;
END $$;

SELECT (SELECT count(*) FROM stage_orders) AS don_hang, (SELECT count(*) FROM stage_items) AS dong_hang;

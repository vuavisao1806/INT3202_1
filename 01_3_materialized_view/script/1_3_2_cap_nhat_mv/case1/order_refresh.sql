-- Chiến lược A khi muốn dashboard luôn mới: làm mới toàn bộ sau mỗi đơn hàng
\set cid random(1, 200000)
\set p1 random(1, 5000)
\set p2 random(1, 5000)
\set p3 random(1, 5000)
BEGIN;
INSERT INTO orders VALUES (nextval('new_order_seq'), :cid, now()::timestamp, 'completed');
INSERT INTO order_items (order_id, line_no, product_id, quantity, unit_price)
SELECT currval('new_order_seq'), x.line_no, p.product_id, x.qty, p.unit_price
FROM (VALUES (1, :p1, 1), (2, :p2, 2), (3, :p3, 1)) AS x(line_no, pid, qty)
JOIN products p ON p.product_id = x.pid;
END;
REFRESH MATERIALIZED VIEW mv_dt;

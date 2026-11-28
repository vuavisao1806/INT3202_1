-- =====================================================================
-- 1.3.1  Dữ liệu thử nghiệm: hệ thống bán hàng trực tuyến
-- Chạy: psql -d mvlab -v n_orders=2000000 -f 01_schema_data.sql
-- =====================================================================
\set ON_ERROR_STOP on
\if :{?n_orders}
\else
  \set n_orders 2000000
\endif

DROP TABLE IF EXISTS order_items, orders, products, customers CASCADE;

SELECT setseed(0.42);   -- cố định bộ sinh số ngẫu nhiên để kết quả lặp lại được

-- 10 tỉnh/thành, phân bố lệch (Hà Nội, TP.HCM chiếm phần lớn khách hàng)
CREATE TABLE customers (
    customer_id  int PRIMARY KEY,
    full_name    text NOT NULL,
    city         text NOT NULL,
    segment      text NOT NULL,
    created_at   date NOT NULL
);

INSERT INTO customers
SELECT i,
       'Khách hàng ' || i,
       (ARRAY['Hà Nội','TP. Hồ Chí Minh','Hà Nội','TP. Hồ Chí Minh','Đà Nẵng',
              'Hải Phòng','Cần Thơ','Huế','Nha Trang','Quảng Ninh'])[1 + floor(random()*10)::int],
       (ARRAY['Cá nhân','Cá nhân','Cá nhân','Doanh nghiệp','VIP'])[1 + floor(random()*5)::int],
       date '2022-01-01' + floor(random()*1000)::int
FROM generate_series(1, 200000) AS i;

-- 5.000 sản phẩm thuộc 20 danh mục
CREATE TABLE products (
    product_id   int PRIMARY KEY,
    product_name text NOT NULL,
    category     text NOT NULL,
    unit_price   numeric(12,0) NOT NULL
);

INSERT INTO products
SELECT i,
       'Sản phẩm ' || i,
       (ARRAY['Điện thoại','Laptop','Máy tính bảng','Phụ kiện','Âm thanh',
              'Đồng hồ','Máy ảnh','Gia dụng','Nhà bếp','Thời trang nam',
              'Thời trang nữ','Giày dép','Mỹ phẩm','Sách','Đồ chơi',
              'Thể thao','Văn phòng phẩm','Thực phẩm','Mẹ và bé','Ô tô - xe máy'])[1 + (i % 20)],
       (20 + floor(random()*4980)) * 1000           -- 20.000đ .. 5.000.000đ
FROM generate_series(1, 5000) AS i;

-- Đơn hàng trong 2 năm 2024-2025
CREATE TABLE orders (
    order_id     bigint PRIMARY KEY,
    customer_id  int NOT NULL REFERENCES customers,
    order_date   timestamp NOT NULL,
    status       text NOT NULL
);

INSERT INTO orders
SELECT i,
       1 + floor(random()*200000)::int,
       timestamp '2024-01-01' + random() * interval '730 days',
       CASE WHEN random() < 0.90 THEN 'completed'
            WHEN random() < 0.5  THEN 'cancelled'
            ELSE 'returned' END
FROM generate_series(1, :n_orders) AS i;

-- Mỗi đơn có 1-5 dòng hàng; sản phẩm phổ biến (id nhỏ) được mua nhiều hơn
CREATE TABLE order_items (
    order_id     bigint NOT NULL REFERENCES orders,
    line_no      int    NOT NULL,
    product_id   int    NOT NULL REFERENCES products,
    quantity     int    NOT NULL,
    unit_price   numeric(12,0) NOT NULL,
    PRIMARY KEY (order_id, line_no)
);

INSERT INTO order_items
SELECT x.order_id, x.line_no, x.product_id,
       1 + floor(random()*3)::int,
       p.unit_price
FROM (
    SELECT o.order_id, g.line_no,
           1 + floor(5000 * power(random(), 2))::int AS product_id
    FROM orders o
    CROSS JOIN LATERAL generate_series(1, 1 + floor(random()*5)::int + (o.order_id * 0)::int) AS g(line_no)
) x
JOIN products p USING (product_id);

CREATE INDEX ON orders (customer_id);
CREATE INDEX ON orders (order_date);
CREATE INDEX ON order_items (product_id);

VACUUM ANALYZE;

SELECT 'customers' AS bang, count(*) FROM customers
UNION ALL SELECT 'products', count(*) FROM products
UNION ALL SELECT 'orders', count(*) FROM orders
UNION ALL SELECT 'order_items', count(*) FROM order_items;

SELECT pg_size_pretty(pg_database_size(current_database())) AS kich_thuoc_csdl;

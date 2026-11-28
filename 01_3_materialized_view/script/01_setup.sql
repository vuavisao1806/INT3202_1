-- PostgreSQL | Chạy một lần trong database lab bằng pgAdmin hoặc psql.
-- Mỗi lần chạy XOÁ schema revenue_lab cũ rồi dựng lại từ đầu. Lệnh DROP nằm
-- ngoài transaction để giải phóng dung lượng đĩa ngay, trước khi nạp bộ mới;
-- vì vậy nếu phần dựng sau đó lỗi, bộ dữ liệu cũ cũng đã mất.
-- Muốn giữ nhiều bộ dữ liệu cùng lúc, dùng các database lab riêng.
DROP SCHEMA IF EXISTS revenue_lab CASCADE;
BEGIN;
CREATE SCHEMA revenue_lab;

-- Ba tham số quy mô và ngày chốt. Lưu giá trị cố định trong một View
-- cấu hình để các phiên sau dùng cùng ngày, kể cả khi chạy qua nửa đêm.
-- Tham số tuỳ chọn: đặt lab.n_orders, lab.n_users, lab.history_days cho phiên
-- thì dùng giá trị đó, không đặt thì dùng giá trị mặc định ở cuối mỗi dòng.
--   psql:    PGOPTIONS='-c lab.n_orders=20000000' psql -X -d ten_database -f 01_setup.sql
--   pgAdmin: chạy SET lab.n_orders = '20000000'; trong cùng Query Tool trước script.
DO $config$
DECLARE
    n_orders CONSTANT integer := coalesce(nullif(current_setting('lab.n_orders', true), ''), '5000000')::integer;
    n_users CONSTANT integer := coalesce(nullif(current_setting('lab.n_users', true), ''), '100000')::integer;
    history_days CONSTANT integer := coalesce(nullif(current_setting('lab.history_days', true), ''), '5')::integer;
    report_day CONSTANT date := (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date - 1;
BEGIN
    IF least(n_orders, n_users, history_days) < 1 THEN
        RAISE EXCEPTION 'Các tham số quy mô phải lớn hơn 0';
    END IF;
    EXECUTE format('CREATE VIEW revenue_lab.config AS
        SELECT %L::integer AS n_orders, %L::integer AS n_users,
               %L::integer AS history_days, %L::date AS report_day',
        n_orders, n_users, history_days, report_day);
END
$config$;

CREATE TABLE revenue_lab.provinces (
    province_id smallint PRIMARY KEY,
    name text NOT NULL UNIQUE
);
-- ID nội bộ của lab. Tên theo danh mục 34 đơn vị hành chính cấp tỉnh.
INSERT INTO revenue_lab.provinces VALUES
    (1,'Hà Nội'), (2,'Cao Bằng'), (3,'Tuyên Quang'), (4,'Điện Biên'),
    (5,'Lai Châu'), (6,'Sơn La'), (7,'Lào Cai'), (8,'Thái Nguyên'),
    (9,'Lạng Sơn'), (10,'Quảng Ninh'), (11,'Bắc Ninh'), (12,'Phú Thọ'),
    (13,'Hải Phòng'), (14,'Hưng Yên'), (15,'Ninh Bình'), (16,'Thanh Hóa'),
    (17,'Nghệ An'), (18,'Hà Tĩnh'), (19,'Quảng Trị'), (20,'Huế'),
    (21,'Đà Nẵng'), (22,'Quảng Ngãi'), (23,'Gia Lai'), (24,'Đắk Lắk'),
    (25,'Khánh Hòa'), (26,'Lâm Đồng'), (27,'Đồng Nai'), (28,'Hồ Chí Minh'),
    (29,'Tây Ninh'), (30,'Đồng Tháp'), (31,'Vĩnh Long'), (32,'An Giang'),
    (33,'Cần Thơ'), (34,'Cà Mau');

CREATE TABLE revenue_lab.users (
    user_id integer PRIMARY KEY,
    name text NOT NULL,
    province_id smallint NOT NULL REFERENCES revenue_lab.provinces(province_id)
);
INSERT INTO revenue_lab.users
SELECT i, 'User ' || i, 1 + (i - 1) % 34
FROM generate_series(1, (SELECT n_users FROM revenue_lab.config)) AS g(i);

CREATE TABLE revenue_lab.orders (
    order_id bigint PRIMARY KEY,
    amount integer NOT NULL CHECK (amount > 0),
    user_id integer NOT NULL,
    status text NOT NULL CHECK (status IN ('completed','pending','cancelled')),
    order_day date NOT NULL
);

-- Sinh theo thứ tự ngày; chia lô để giới hạn kích thước mỗi generate_series.
-- Các biểu thức xác định giúp tái lập cùng một phân bố giữa các lần dựng DB.
DO $load$
DECLARE
    cfg revenue_lab.config%ROWTYPE;
    first_row bigint := 0;
    batch_size CONSTANT integer := 100000;
BEGIN
    SELECT * INTO STRICT cfg FROM revenue_lab.config;
    WHILE first_row < cfg.n_orders LOOP
        INSERT INTO revenue_lab.orders (order_id, amount, user_id, status, order_day)
        SELECT i + 1, (1000 + (i * 7919) % 999001)::integer,
               1 + (i % cfg.n_users)::integer,
               CASE ((i + i / 10) % 10)
                   WHEN 8 THEN 'pending' WHEN 9 THEN 'cancelled'
                   ELSE 'completed'
               END,
               cfg.report_day - ((cfg.n_orders - 1 - i) * cfg.history_days / cfg.n_orders)::integer
        FROM generate_series(first_row, least(first_row + batch_size, cfg.n_orders::bigint) - 1) AS s(i);
        first_row := first_row + batch_size;
    END LOOP;
END
$load$;

-- Kiểm tra FK theo tập sau khi nạp xong toàn bộ dữ liệu.
ALTER TABLE revenue_lab.orders ADD FOREIGN KEY (user_id) REFERENCES revenue_lab.users(user_id);
CREATE INDEX orders_day_idx ON revenue_lab.orders (order_day);
ANALYZE revenue_lab.provinces;
ANALYZE revenue_lab.users;
ANALYZE revenue_lab.orders;

-- Bù 0 nếu một tỉnh không có đơn. Chỉ tổng hợp các đơn của ngày đã chốt.
CREATE VIEW revenue_lab.v_revenue AS
SELECT p.province_id, p.name AS province_name, coalesce(r.total_vnd, 0::bigint) AS total_vnd
FROM revenue_lab.provinces AS p
LEFT JOIN (
    SELECT u.province_id, sum(o.amount) AS total_vnd
    FROM revenue_lab.orders AS o
    JOIN revenue_lab.users AS u ON u.user_id = o.user_id
    WHERE o.order_day = (SELECT report_day FROM revenue_lab.config)
      AND o.status = 'completed'
    GROUP BY u.province_id
) AS r ON r.province_id = p.province_id;

-- Dùng chính định nghĩa của View để hai báo cáo luôn có cùng logic.
CREATE MATERIALIZED VIEW revenue_lab.mv_revenue AS
SELECT province_id, province_name, total_vnd FROM revenue_lab.v_revenue;
ANALYZE revenue_lab.mv_revenue;
COMMIT;

SELECT n_orders, n_users, history_days, report_day FROM revenue_lab.config;

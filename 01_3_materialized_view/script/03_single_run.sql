-- PostgreSQL | pgAdmin Query Tool hoặc psql | Chạy từng khối sau 01_setup.sql.
-- 01. Ngữ cảnh, số đơn thực tế của ngày báo cáo và phân bố vật lý.
SELECT version(), current_setting('shared_buffers') AS shared_buffers,
       current_setting('work_mem') AS work_mem,
       current_setting('max_parallel_workers_per_gather') AS max_workers_per_gather;
SELECT c.report_day, c.n_orders, c.n_users, c.history_days,
       (SELECT count(*) FROM revenue_lab.orders o WHERE o.order_day = c.report_day) AS orders_on_report_day
FROM revenue_lab.config c;

-- 02. Kiểu đối tượng, dữ liệu lưu trữ, định nghĩa và chỉ mục.
SELECT relname, relkind, -- r = table, v = view, m = materialized view
       CASE WHEN relkind IN ('r','m') THEN pg_relation_size(oid) END AS main_bytes,
       CASE WHEN relkind IN ('r','m') THEN pg_total_relation_size(oid) END AS total_bytes
FROM pg_class
WHERE relnamespace = 'revenue_lab'::regnamespace
  AND relname IN ('orders','users','provinces','v_revenue','mv_revenue') ORDER BY relname;
SELECT viewname, definition FROM pg_views WHERE schemaname = 'revenue_lab';
SELECT matviewname, ispopulated, definition FROM pg_matviews WHERE schemaname = 'revenue_lab';
SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'revenue_lab' ORDER BY tablename, indexname;

-- 03. Chạy mỗi kế hoạch một lần. Ghi Execution Time, actual rows, loops,
-- shared hit/read, loại scan, aggregate, và số workers thực sự được dùng.
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, SUMMARY ON)
SELECT province_id, province_name, total_vnd FROM revenue_lab.v_revenue ORDER BY province_id;

EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, SUMMARY ON)
SELECT province_id, province_name, total_vnd FROM revenue_lab.mv_revenue ORDER BY province_id;

-- 04. Kiểm tra từng tỉnh sau phần đo. Mong đợi 34 hàng và mọi matches = true.
SELECT province_id, v.province_name, v.total_vnd AS view_vnd, m.total_vnd AS mv_vnd,
       coalesce(v.total_vnd = m.total_vnd AND v.province_name = m.province_name, false) AS matches
FROM revenue_lab.v_revenue v FULL JOIN revenue_lab.mv_revenue m USING (province_id)
ORDER BY province_id;

-- 05. Full Refresh. EXPLAIN không chạy được với REFRESH; REFRESH thực thi lại
-- đúng truy vấn của v_revenue (kế hoạch ở khối 03), rồi ghi kết quả ra một file
-- mới và thay file cũ. Bằng chứng: filenode đổi sau REFRESH. Trong lúc chạy,
-- mv_revenue bị khoá ACCESS EXCLUSIVE, mọi lượt đọc MV phải chờ.
SELECT pg_relation_filenode('revenue_lab.mv_revenue') AS filenode_before;

-- Đo cả hai bằng cùng một cách (clock_timestamp, gồm lập kế hoạch và thực thi).
-- Xem kết quả ở thông báo NOTICE (tab Messages trong pgAdmin).
DO $refresh$
DECLARE
    started timestamptz;
    view_ms numeric;
    refresh_ms numeric;
BEGIN
    started := clock_timestamp();
    EXECUTE 'SELECT province_id, province_name, total_vnd
             FROM revenue_lab.v_revenue ORDER BY province_id';
    view_ms := 1000 * extract(epoch FROM clock_timestamp() - started);

    started := clock_timestamp();
    REFRESH MATERIALIZED VIEW revenue_lab.mv_revenue;
    refresh_ms := 1000 * extract(epoch FROM clock_timestamp() - started);

    RAISE NOTICE 'View: % ms | REFRESH MATERIALIZED VIEW: % ms | REFRESH / View = %',
        round(view_ms, 3), round(refresh_ms, 3), round(refresh_ms / view_ms, 2);
END
$refresh$;

SELECT pg_relation_filenode('revenue_lab.mv_revenue') AS filenode_after;

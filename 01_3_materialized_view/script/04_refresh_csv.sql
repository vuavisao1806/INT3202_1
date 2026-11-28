-- psql -X -d ten_database -v out=ten_file.csv -f 04_refresh_csv.sql
-- Bỏ -v out thì ghi ra refresh_vs_view.csv. File nằm trong thư mục làm việc của psql;
-- trùng tên sẽ bị ghi đè, nên đặt tên riêng cho mỗi quy mô (vd. refresh_vs_view_10m.csv).
--
-- So sánh chi phí một lần Full Refresh (REFRESH MATERIALIZED VIEW) với một lần
-- chạy View. EXPLAIN không chạy được với REFRESH, nên cả hai vế cùng đo bằng
-- clock_timestamp(): gồm lập kế hoạch và thực thi, không gồm gửi kết quả về client.
-- Trong lúc REFRESH, mv_revenue bị khoá ACCESS EXCLUSIVE. Dữ liệu nguồn không đổi
-- nên nội dung MV sau khi chạy vẫn như cũ.
\set ON_ERROR_STOP on
\if :{?out}
\else
    \set out refresh_vs_view.csv
\endif

BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ;
CREATE TEMP TABLE refresh_times (
    run_no integer PRIMARY KEY,
    view_wall_ms numeric,
    refresh_ms numeric
) ON COMMIT DROP;

DO $measure$
DECLARE
    repetitions CONSTANT integer := 10;
    view_sql CONSTANT text := 'SELECT province_id, province_name, total_vnd
                               FROM revenue_lab.v_revenue ORDER BY province_id';
    step_name text;
    iteration integer;
    started timestamptz;
    vw_ms numeric;
    r_ms numeric;
BEGIN
    -- Đo xen kẽ, đổi thứ tự giữa các lượt để không vế nào luôn được chạy trước.
    FOR iteration IN 0..repetitions LOOP
        FOREACH step_name IN ARRAY CASE WHEN iteration % 2 = 0
                THEN ARRAY['view', 'refresh']
                ELSE ARRAY['refresh', 'view'] END LOOP
            started := clock_timestamp();
            IF step_name = 'view' THEN
                EXECUTE view_sql;
                vw_ms := 1000 * extract(epoch FROM clock_timestamp() - started);
            ELSE
                REFRESH MATERIALIZED VIEW revenue_lab.mv_revenue;
                r_ms := 1000 * extract(epoch FROM clock_timestamp() - started);
            END IF;
        END LOOP;
        -- Lượt 0 làm nóng cả hai vế, không ghi kết quả.
        IF iteration > 0 THEN
            INSERT INTO refresh_times VALUES (iteration, round(vw_ms, 3), round(r_ms, 3));
        END IF;
    END LOOP;
END
$measure$;

SELECT * FROM refresh_times ORDER BY run_no;
\o :out
COPY (SELECT * FROM refresh_times ORDER BY run_no) TO STDOUT WITH (FORMAT csv, HEADER true);
\o
\echo 'Đã ghi kết quả vào' :out
COMMIT;

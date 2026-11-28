-- psql -X -d ten_database -v out=ten_file.csv -f 02_benchmark_csv.sql
-- Bỏ -v out thì ghi ra view_vs_mv.csv. File nằm trong thư mục làm việc của psql;
-- trùng tên sẽ bị ghi đè, nên đặt tên riêng cho mỗi quy mô (vd. view_vs_mv_10m.csv).
\set ON_ERROR_STOP on
\if :{?out}
\else
    \set out view_vs_mv.csv
\endif

BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ;
CREATE TEMP TABLE read_times (
    run_no integer PRIMARY KEY,
    view_ms numeric,
    materialized_view_ms numeric,
    view_shared_hit bigint,
    view_shared_read bigint,
    materialized_view_shared_hit bigint,
    materialized_view_shared_read bigint
) ON COMMIT DROP;

DO $measure$
DECLARE
    repetitions CONSTANT integer := 10;
    relation_name text;
    iteration integer;
    plan_doc json;
    v_ms numeric; v_hit bigint; v_read bigint;
    m_ms numeric; m_hit bigint; m_read bigint;
BEGIN
    -- Đo xen kẽ: mỗi lượt chạy cả View và Materialized View, đổi thứ tự
    -- giữa các lượt để không đối tượng nào luôn được chạy trước.
    FOR iteration IN 0..repetitions LOOP
        FOREACH relation_name IN ARRAY CASE WHEN iteration % 2 = 0
                THEN ARRAY['v_revenue', 'mv_revenue']
                ELSE ARRAY['mv_revenue', 'v_revenue'] END LOOP
            EXECUTE format(
                'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, SUMMARY ON, FORMAT JSON)
                 SELECT province_id, province_name, total_vnd FROM revenue_lab.%I ORDER BY province_id',
                relation_name
            ) INTO plan_doc;
            -- Buffers của nút gốc đã cộng dồn mọi nút con và các parallel worker;
            -- không gồm buffers của giai đoạn lập kế hoạch.
            IF relation_name = 'v_revenue' THEN
                v_ms := (plan_doc -> 0 ->> 'Execution Time')::numeric;
                v_hit := (plan_doc -> 0 -> 'Plan' ->> 'Shared Hit Blocks')::bigint;
                v_read := (plan_doc -> 0 -> 'Plan' ->> 'Shared Read Blocks')::bigint;
            ELSE
                m_ms := (plan_doc -> 0 ->> 'Execution Time')::numeric;
                m_hit := (plan_doc -> 0 -> 'Plan' ->> 'Shared Hit Blocks')::bigint;
                m_read := (plan_doc -> 0 -> 'Plan' ->> 'Shared Read Blocks')::bigint;
            END IF;
        END LOOP;
        -- Lượt 0 làm nóng cả hai đối tượng, không ghi kết quả.
        IF iteration > 0 THEN
            INSERT INTO read_times VALUES (iteration, v_ms, m_ms, v_hit, v_read, m_hit, m_read);
        END IF;
    END LOOP;
END
$measure$;

SELECT * FROM read_times ORDER BY run_no;
-- \copy không nhận biến psql, nên dùng COPY TO STDOUT và chuyển hướng bằng \o.
\o :out
COPY (SELECT * FROM read_times ORDER BY run_no) TO STDOUT WITH (FORMAT csv, HEADER true);
\o
\echo 'Đã ghi kết quả vào' :out
COMMIT;

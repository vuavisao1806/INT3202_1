# INT3202 1 - Thực nghiệm cho báo cáo môn Hệ quản trị cơ sở dữ liệu

Repo chứa script và kết quả đo dùng trong báo cáo so sánh PostgreSQL với MySQL. Mỗi thư mục ứng với một
mục của báo cáo, bên trong có `script/` (code) và `ket_qua/` (số liệu đã đo).

```
01_3_materialized_view  1.3    Materialized View trong PostgreSQL
01_4_function           1.4    Function trong PostgreSQL
01_5_trigger            1.5    Trigger trong PostgreSQL
02_1_ssi_anomaly        2.1    Ví dụ write skew (anomaly) tại cơ chế Snapshot Isolation (SI)
02_2_1_sibench          2.2.1  Benchmark SIBENCH
02_2_2_dbt2++           2.2.2  Benchmark DBT2++
02_2_3_ticket           2.2.3  Case study hệ thống bán vé
```

## Môi trường

Thư viện Python dùng chung cho cả repo:

```bash
pip install -r 02_1_ssi_anomaly/script/requirements.txt
```

Mục 1.4 và 1.5 dùng PostgreSQL 16 trong Docker (cổng 5433, mật khẩu thử nghiệm `pg`); tài khoản MySQL đọc từ
biến môi trường `MYSQL_*`. Mục 1.3 chạy trên PostgreSQL 18, kết nối lấy từ các biến chuẩn của psql.

```bash
docker run -d --name hqtcsdl-pg16 -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=pg postgres:16
```

Chương 2 chạy trên PostgreSQL 18 và MySQL, dữ liệu đặt trên tmpfs, dựng bằng `02_2_1_sibench/script/tmpfs_db.sh`.
Instance PostgreSQL tmpfs cũng dùng cổng 5433 như container Docker của chương 1, nên phải tắt cái này
trước khi chạy cái kia (`docker stop hqtcsdl-pg16` hoặc `tmpfs_db.sh stop pg`). Mỗi thư mục của chương 2 có
`README.md` tóm tắt; hướng dẫn và phân tích chi tiết nằm ở `script/README.md`.

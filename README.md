# INT3202 1 - Thực nghiệm cho báo cáo môn Hệ quản trị cơ sở dữ liệu

Repo chứa script và kết quả đo dùng trong báo cáo so sánh PostgreSQL với MySQL. Mỗi thư mục ứng với một
mục của báo cáo, bên trong có `script/` (code) và `ket_qua/` (số liệu đã đo).

```
01_4_function        1.4    Function trong PostgreSQL
01_5_trigger         1.5    Trigger trong PostgreSQL
02_1_ssi_anomaly     2.1    Cơ chế SSI: ví dụ write skew
02_2_1_sibench       2.2.1  Benchmark SIBench
02_2_2_dbt2pp        2.2.2  Benchmark DBT-2++
02_2_3_ticket        2.2.3  Case study hệ thống bán vé
02_2_4_smallbank     SmallBank (đã đo, báo cáo chưa có mục riêng)
docker               Dockerfile PostgreSQL 16 dùng cho chương 1
```

Mục 1.3 (Materialized View) chưa có code trong repo.

## Môi trường

Chương 1 dùng PostgreSQL 16 trong Docker (cổng 5433, mật khẩu thử nghiệm `pg`); tài khoản MySQL đọc từ
biến môi trường `MYSQL_*`.

```bash
docker build -t hqtcsdl-pg16-ivm docker
docker run -d --name hqtcsdl-pg16 -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=pg hqtcsdl-pg16-ivm
```

Chương 2 chạy trên Ubuntu, dữ liệu đặt trên tmpfs, dựng bằng `02_2_1_sibench/script/tmpfs_db.sh`. Hướng dẫn
chi tiết của bản gốc nằm ở `script/README_goc.md` trong từng thư mục (đường dẫn import đã sửa cho khớp
cấu trúc repo này).

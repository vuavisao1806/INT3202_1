# INT3202 1 - Thực nghiệm cho báo cáo môn Hệ quản trị cơ sở dữ liệu

Repo chứa script và kết quả đo dùng trong báo cáo so sánh PostgreSQL với MySQL. Mỗi thư mục ứng với một
mục của báo cáo, bên trong có `script/` (code để chạy lại), `ket_qua/` (số liệu đã đo, đúng với số trong
báo cáo) và một `README.md` ngắn.

```
01_3_materialized_view   1.3  Materialized View (1.3.1 View và MV, 1.3.2 chiến lược cập nhật MV)
01_4_function            1.4  Function trong PostgreSQL
01_5_trigger             1.5  Trigger trong PostgreSQL (1.5.1 khác biệt với MySQL, 1.5.2 mức dòng và mức câu lệnh)
02_1_ssi                 2.1  Cơ chế Serializable snapshot isolation (demo bất thường)
02_2_hieu_nang           2.2  Hiệu năng SSI trong PostgreSQL và Locking trong MySQL
docker                   Dockerfile PostgreSQL 16 + pg_ivm dùng cho các thử nghiệm
```

Số mục theo dàn ý báo cáo. Bản PDF hiện tại còn một mục Materialized View trùng nên Function và
Trigger đang hiện là 1.5 và 1.6.

## Môi trường

PostgreSQL 16 chạy trong Docker, cổng 5433, user `postgres`, mật khẩu thử nghiệm `pg`:

```bash
docker build -t hqtcsdl-pg16-ivm docker
docker run -d --name hqtcsdl-pg16 -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=pg hqtcsdl-pg16-ivm
```

MySQL 26.7 cài trực tiếp trên máy. Script đọc tài khoản MySQL từ biến môi trường `MYSQL_HOST`,
`MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` nên trong repo không có mật khẩu nào.

Python 3 cần `psycopg2-binary`, `pymysql`, `psutil` và `matplotlib` (để vẽ hình). Trên Windows nên đặt
`PYTHONUTF8=1` vì log có tiếng Việt.

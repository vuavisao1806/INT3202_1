# DBT-2++ (Ports & Grittner 2012, §8.2) tự triển khai

Thí nghiệm này lặp lại Hình 5a của paper: TPC-C có thêm giao dịch Credit Check, chạy trên tmpfs, thay đổi tỉ lệ giao dịch chỉ đọc từ 0 đến 100 %, rồi so throughput của từng cấu hình với SI. Khác paper ở chỗ phía "khóa" là InnoDB SERIALIZABLE (khóa thật của MySQL), thay vì S2PL do tác giả tự cài trong PostgreSQL.

## Nguồn và các thay đổi so với TPC-C chuẩn

| Thay đổi | Nguồn |
|---|---|
| Thêm Credit Check, SQL giữ đúng Hình 5.1 | Cahill (2009), luận án, §5.3.2 |
| Credit Check chạy cùng tần suất với Delivery: NO 45 : PAY 43 : CC 4 : DLVY 4 : OS 4 : SL 4 | Cahill §5.3.4 |
| Không cập nhật `w_ytd` | Ports §8.2 ("omitting the warehouse year-to-date totals") |
| Cache dữ liệu chỉ đọc ở client: `w_tax` và bảng `item` | Ports §8.2, Cahill §5.3.1 |
| Không ghi `history`, không think time, không mô phỏng terminal; báo cáo tổng TPS của mọi loại giao dịch | Cahill §5.3.1 |
| Đổi tỉ lệ chỉ đọc f: OS và SL chia đều f, bốn loại cập nhật chia (1 − f) theo đúng 45:43:4:4 | Ports §8.2 ("keeping the transaction proportions otherwise identical") |
| Mix chuẩn có 8/104 ≈ 7,7 % giao dịch chỉ đọc (paper ghi "8 %"), ký hiệu `std` | |
| 10 warehouse, khoảng 1 GB mỗi hệ (paper dùng 25 warehouse, 3 GB). Mỗi worker một warehouse "nhà" như terminal TPC-C | Cahill có đo W = 10 (§5.3.6) |

Các quyết định riêng của script này:

- **Đọc rồi ghi cùng một hàng thì dùng `SELECT … FOR UPDATE`.** Áp dụng cho district và stock trong New Order, customer trong Payment, new_order và orders trong Delivery. Credit Check là ngoại lệ: giữ đúng Hình 5.1 (SELECT thường).
- **New Order khóa stock theo thứ tự `(s_w_id, s_i_id)`.**
- **PostgreSQL: mọi phiên chạy với `SET enable_seqscan = off`.** Muốn chạy không ép thì thêm `--pg-allow-seqscan`.
- **Mỗi lượt đo bắt đầu từ cùng một dữ liệu.** `tpcc_base` được chép sang `tpcc_run` trước mỗi lượt:
  - PostgreSQL: `CREATE DATABASE … TEMPLATE … STRATEGY FILE_COPY`.
  - MySQL: `CREATE TABLE … LIKE` rồi `INSERT … SELECT`.

## Các cấu hình

| Tên | Hệ, mức cô lập | Giao dịch chỉ đọc (OS, SL) | Mốc chuẩn hóa |
|---|---|---|---|
| `pg-si` | PostgreSQL REPEATABLE READ (SI) | `BEGIN … READ ONLY` | chính nó |
| `pg-ssi` | PostgreSQL SERIALIZABLE (SSI) | `BEGIN … READ ONLY` (bật tối ưu safe snapshot) | `pg-si` |
| `pg-ssi-noro` | PostgreSQL SERIALIZABLE (SSI) | không khai báo, giống "SSI (no r/o opt.)" trong Hình 5 | `pg-si` |
| `my-ser` | InnoDB SERIALIZABLE | `START TRANSACTION READ ONLY` (vẫn lấy khóa S) | không có, cột để trống |

`summary.csv` có hai cột chuẩn hóa:

- `norm_own_baseline`: so với mốc của chính hệ đó.
- `norm_pg_si`: so mọi cấu hình với `pg-si`. Cột này chỉ có giá trị khi `pg-si` nằm trong cùng một lần `run`. Nếu chạy PG và MySQL thành hai lần riêng như hướng dẫn bên dưới, cột này của MySQL sẽ để trống; khi đó lấy `tps` của hai file `summary.csv` rồi chia trực tiếp.

## Chỉ số

Giống `sibench.py`, thêm vài cột riêng cho DBT-2++:

- **Throughput:** `tps` là số giao dịch hoàn tất trong một giây. Một giao dịch retry rồi commit vẫn chỉ tính một lần. 1 % New Order cố ý ROLLBACK (mặt hàng không tồn tại); TPC-C tính các giao dịch này là hoàn tất.
- **Dao động:** `tps_min` và `tps_max` qua các lần lặp.
- **Tỉ lệ abort:** `abort_rate_pct` bằng số lần thử bị hủy chia tổng số lần thử. `ser_fail_causes` tách theo nguyên nhân:
  - `pg_40001_concurrent_update`
  - `pg_40001_rw_dependencies`
  - `my_1213_deadlock`
  - `my_1205_lock_wait_timeout`
- **Request thất bại:** `requests_failed` là số request vẫn lỗi sau 10 lần retry.
- **Chờ khóa:** `lock_wait_count` và `lock_wait_time_ms`, đo như `sibench`:
  - MySQL: lấy chênh lệch `Innodb_row_lock_*`.
  - PostgreSQL: lấy mẫu `pg_stat_activity` mỗi 10 ms.
- **Độ trễ:** `p95_<loại>_ms` cho từng loại NO, PAY, CC, DLVY, OS, SL, và `p95_all_ms` cho tất cả.
- **CPU:** `cpu_busy_pct` là phần trăm CPU của cả máy đang bận trong cửa sổ đo, gồm cả client Python.

`runs.jsonl` lưu đầy đủ từng lượt: số liệu theo từng loại giao dịch, mix thực tế, thời gian reset, và lỗi khác nếu có.

## Chạy

Cần hai instance tmpfs, khởi động bằng `../../02_2_1_sibench/script/tmpfs_db.sh start all`. Thư viện Python: `pip install -r ../../02_1_ssi_anomaly/script/requirements.txt`.

Mỗi hệ cần khoảng 2 GB trên `/dev/shm` (`tpcc_base` cộng `tpcc_run`), nên chạy từng hệ một rồi xóa dữ liệu của hệ đó.

1. PostgreSQL, khoảng 130 phút: 3 cấu hình × 7 tỉ lệ × 5 lần lặp × (15 s làm nóng + 60 s đo).

   ```bash
   python dbt2pp.py load --engine pg --warehouses 10
   ```
   ```bash
   python dbt2pp.py run pg-si pg-ssi pg-ssi-noro --reps 5 > results_pg.log 2>&1
   ```
   ```bash
   python dbt2pp.py drop --engine pg
   ```

2. MySQL: 1 cấu hình × 7 tỉ lệ × 5 lần lặp, mỗi lượt thêm khoảng 10–15 s chép lại dữ liệu.

   ```bash
   python dbt2pp.py load --engine my --warehouses 10
   ```
   ```bash
   python dbt2pp.py run my-ser --reps 5 > results_my.log 2>&1
   ```
   ```bash
   python dbt2pp.py drop --engine my
   ```

Tùy chọn của `run`:

| Tùy chọn | Mặc định | Ý nghĩa |
|---|---|---|
| `--ro-fractions` | `0,std,20,40,60,80,100` | các tỉ lệ chỉ đọc cần đo |
| `--workers` | `4` | số worker |
| `--warmup` / `--duration` / `--reps` | 15 / 60 / 3 | giây làm nóng, giây đo, số lần lặp |
| `--quick` | | 2 s làm nóng, đo 10 s, 1 lần lặp |
| `--pg-allow-seqscan` | | không ép `enable_seqscan = off` |
| `--max-retries` | 10 | số lần retry tối đa mỗi request |
| `--lock-wait-timeout` | 50 | `innodb_lock_wait_timeout`, đơn vị giây |

## File thủ công từng bước

| File | Nội dung |
|---|---|
| `SSI03_Credit_Check_PostgreSQL_pgAdmin.sql` | Credit Check song song với New Order cho cùng một khách hàng. Section A (RR), Section B (SER), Section C (SER, A commit trước) |
| `SSI03_Credit_Check_MySQL_Workbench.sql` | Section A (RR), Section B (SER) |

Mỗi file chạy trên hai kết nối, theo đúng thứ tự từng bước ghi trong file.

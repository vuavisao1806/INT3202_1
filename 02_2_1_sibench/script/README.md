# SIBench: PostgreSQL SSI và MySQL/InnoDB SERIALIZABLE

Bản này tự triển khai SIBench theo Ports & Grittner (2012), §8.1.

- **Bảng:** `sibench(k INT PRIMARY KEY, v INT)` gồm N hàng. Không có index trên `v`, nên truy vấn Q bắt buộc phải quét toàn bảng.
- **Request:** mỗi request là đúng **một** giao dịch, chọn ngẫu nhiên với tỷ lệ 50/50 (đổi được bằng `--read-ratio`):
  - **Q:** `SELECT k FROM sibench ORDER BY v, k LIMIT 1`
  - **U:** `UPDATE sibench SET v = v + 1 WHERE k = :k`, với `k` ngẫu nhiên.
- **Worker:** mỗi worker chạy trong một process riêng, dùng một kết nối riêng.

## Các cấu hình

| Tên | Hệ, mức cô lập | Một lần thử gồm | Round trip |
|---|---|---|---|
| `pg-si` | PostgreSQL REPEATABLE READ (SI) | `BEGIN ISOLATION LEVEL …`, câu lệnh, `COMMIT` | 3 |
| `pg-ssi` | PostgreSQL SERIALIZABLE (SSI) | `BEGIN ISOLATION LEVEL …`, câu lệnh, `COMMIT` | 3 |
| `my-ser-ac0` | InnoDB SERIALIZABLE, `autocommit=0` | câu lệnh, `COMMIT` (Q chạy như `SELECT … FOR SHARE`) | 2 |
| `my-ser-ac1` | InnoDB SERIALIZABLE, `autocommit=1` | câu lệnh (Q đọc snapshot, không khóa) | 1 |

## Các chỉ số đo

Một request chỉ được tính nếu nó **bắt đầu và kết thúc** trong cửa sổ đo. Thời gian warmup không tính.

| Chỉ số | Định nghĩa |
|---|---|
| `committed_tps` | Số request commit thành công chia cho thời gian đo. Request phải retry 3 lần rồi mới commit vẫn chỉ tính 1. |
| `latency_ms.{Q,U,all}` | Các giá trị p50, p95, p99, mean, max của request đã commit. Tính từ lần thử đầu tiên đến lúc commit thành công, **bao gồm cả thời gian chờ khóa và các lần retry**. |
| `aborted_attempts`, `aborted_by_cause`, `aborted_by_type` | Số **lần thử** bị hủy, tách theo nguyên nhân và theo Q/U. |
| `requests_retried` | Số request phải retry ít nhất 1 lần rồi mới commit được. |
| `requests_failed` | Số request bỏ cuộc: hết `--max-retries` (mặc định 10), hoặc gặp lỗi không retry được (ghi trong `other_errors`). |
| `lock_waits.count`, `lock_waits.time_ms` | Số lượt chờ khóa và tổng thời gian chờ. Cách đo khác nhau giữa hai hệ, xem bảng dưới. |

Các nguyên nhân hủy được phân loại như sau:

| Mã trong kết quả | Ý nghĩa |
|---|---|
| `pg_40001_concurrent_update` | Hai giao dịch ghi cùng một hàng (ww-conflict, first-updater-wins). Xảy ra ở **cả SI lẫn SSI**. |
| `pg_40001_rw_dependencies` | SSI phát hiện cấu trúc phụ thuộc đọc–ghi nguy hiểm. Chỉ có ở SSI. |
| `pg_40P01_deadlock` | Deadlock trên PostgreSQL. |
| `my_1213_deadlock` | Deadlock trên InnoDB. |
| `my_1205_lock_wait_timeout` | Hết thời gian chờ khóa trên InnoDB. |

Số lần chờ khóa được đo khác nhau giữa hai hệ:

| Hệ | Nguồn | Ghi chú |
|---|---|---|
| MySQL | Chênh lệch `Innodb_row_lock_waits` và `Innodb_row_lock_time` (ms) trước và sau cửa sổ đo | Bộ đếm tính cho **toàn server**, nên phải chạy trên instance chỉ dành cho lab. |
| PostgreSQL | Lấy mẫu `pg_stat_activity` mỗi 10 ms (đổi bằng `--pg-sample-ms`). Mỗi lần một backend chuyển sang `wait_event_type = 'Lock'` được tính là 1 lượt; thời gian chờ ≈ số mẫu × chu kỳ | Lượt chờ ngắn hơn chu kỳ lấy mẫu có thể bị bỏ sót. |

## Chạy

Thư viện Python: `pip install -r ../../02_1_ssi_anomaly/script/requirements.txt`. Chạy thử nhanh (warmup 2 s, đo 5 s, 1 lần lặp):

```bash
python sibench.py pg-si pg-ssi --quick --rows 10,1000 --workers 1,4
```

Bộ đo của thí nghiệm: N = 10, 100, 1.000, 10.000; 1, 4 và 16 worker; warmup 15 s; đo 60 s; lặp 5 lần, trên tmpfs:

```bash
python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs --warmup 15 --duration 60 --reps 5
```

Khi không truyền `--warmup` và `--duration`, script dùng mặc định warmup 30 s, đo 120 s.

### Instance tmpfs

`tmpfs_db.sh` dựng một instance **riêng** đặt trên `/dev/shm`, gồm cả WAL và redo log. Server chính của máy không bị ảnh hưởng.

| Instance | Địa chỉ | Đăng nhập |
|---|---|---|
| PostgreSQL | `127.0.0.1:5433` | user `postgres`, xác thực trust, chỉ nghe localhost |
| MySQL | `127.0.0.1:3307` | user `ssi`, mật khẩu rỗng |

Khởi động instance PostgreSQL:

```bash
./tmpfs_db.sh start pg
```

Chạy benchmark trên instance đó:

```bash
python sibench.py pg-si pg-ssi --storage tmpfs
```

Kiểm tra trạng thái:

```bash
./tmpfs_db.sh status
```

Dừng instance khi không dùng nữa để giải phóng RAM. Dữ liệu vẫn còn cho tới khi khởi động lại máy:

```bash
./tmpfs_db.sh stop
```

Xóa hẳn dữ liệu trên tmpfs:

```bash
./tmpfs_db.sh destroy
```

Khi chạy với `--storage tmpfs`:

- Script **từ chối chạy** nếu data directory của server mà nó kết nối tới không nằm trên tmpfs.
- Mỗi lượt chạy ghi thêm trường `storage` vào kết quả, kể cả khi chạy trên đĩa. Trường này gồm: data directory, loại filesystem, và các thiết lập ảnh hưởng tới chi phí commit. Với PostgreSQL là `synchronous_commit`, `fsync`, `shared_buffers`; với MySQL là `innodb_flush_log_at_trx_commit`, `sync_binlog`, `innodb_buffer_pool_size`.
- Thư mục kết quả có đuôi `-tmpfs` hoặc `-disk`.

Instance tmpfs dùng thiết lập mặc định của `initdb` / `mysqld --initialize`, `fsync` vẫn bật.

**Với MySQL:** cần cài `mysql-server` trước. Trên Ubuntu, AppArmor mặc định chặn `mysqld` ghi vào những thư mục ngoài `/var/lib/mysql`. Phải thêm đường dẫn vào profile rồi nạp lại (cần sudo). Instance tmpfs chạy với binlog tắt (`log_bin = 0`) và `innodb_buffer_pool_size` 128 MB, bằng đúng `shared_buffers` của PostgreSQL:

```bash
echo '/dev/shm/ssi_bench/ r, /dev/shm/ssi_bench/** rwk,' | sudo tee -a /etc/apparmor.d/local/usr.sbin.mysqld && sudo apparmor_parser -r /etc/apparmor.d/usr.sbin.mysqld
```

Sau đó khởi động instance MySQL:

```bash
./tmpfs_db.sh start my
```

Kết quả được ghi vào `results/<thời điểm chạy>-<disk|tmpfs>/`:

- `runs.jsonl`: mỗi dòng là một lượt chạy, đủ các chỉ số ở trên, kèm phiên bản DB và kết quả kiểm tra kế hoạch thực thi (`plan_full_scan`).
- `summary.csv`: trung vị qua các lần lặp, cho từng tổ hợp (cấu hình, N, số worker).
- `meta.json`: tham số của lần chạy (không lưu mật khẩu).

Trước mỗi lượt, script tạo lại bảng và chạy `EXPLAIN` để chắc chắn Q quét toàn bảng. Nếu không, script in cảnh báo.

## Chạy thủ công từng bước

- `SSI02_SIBench_PostgreSQL_pgAdmin.sql`: chạy trên pgAdmin, ở cả REPEATABLE READ và SERIALIZABLE.
- `SSI02_SIBench_MySQL_Workbench.sql`: chạy trên MySQL Workbench, kết nối tới `127.0.0.1:3307`, user `ssi`, mật khẩu rỗng.

| Section | PostgreSQL | MySQL |
|---|---|---|
| A: U chưa commit, rồi Q | Q không phải chờ | `ac0`: Q phải chờ. `ac1`: Q không phải chờ |
| B: Q đang mở, rồi U | U không phải chờ (Q giữ `SIReadLock` ở SSI) | `ac0`: U phải chờ, vì Q giữ khóa S trên toàn bảng |
| C: hai U cùng một key | B phải chờ, rồi nhận lỗi `40001 concurrent update` và retry | B phải chờ, rồi chạy tiếp mà không báo lỗi |

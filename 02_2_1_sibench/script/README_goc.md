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

Số round trip khác nhau giữa các cấu hình, nên kết quả với 1 worker đã có thể chênh lệch dù chưa có tranh chấp. Mốc 1 worker dùng để tách phần chênh lệch này ra.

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

**Số lần chờ khóa được đo khác nhau giữa hai hệ.** Khi so sánh hai hệ, chỉ dùng chỉ số này để giải thích kết quả của từng hệ, không so trực tiếp với nhau.

| Hệ | Nguồn | Ghi chú |
|---|---|---|
| MySQL | Chênh lệch `Innodb_row_lock_waits` và `Innodb_row_lock_time` (ms) trước và sau cửa sổ đo | Bộ đếm tính cho **toàn server**, nên phải chạy trên instance chỉ dành cho lab. |
| PostgreSQL | Lấy mẫu `pg_stat_activity` mỗi 10 ms (đổi bằng `--pg-sample-ms`). Mỗi lần một backend chuyển sang `wait_event_type = 'Lock'` được tính là 1 lượt; thời gian chờ ≈ số mẫu × chu kỳ | Lượt chờ ngắn hơn chu kỳ lấy mẫu có thể bị bỏ sót. |

## Chạy

Script dùng chung venv với `demo_anomaly`. Chạy thử nhanh (warmup 2 s, đo 5 s, 1 lần lặp):

```bash
../demo_anomaly/.venv/bin/python sibench.py pg-si pg-ssi --quick --rows 10,1000 --workers 1,4
```

Mặc định của script (khi không truyền tham số): N = 10, 100, 1.000, 10.000; 1, 4 và 16 worker; warmup 30 s; đo 120 s; lặp 5 lần. Bộ này mất khoảng **10 giờ cho 4 cấu hình**, nên có thể chạy riêng từng cấu hình:

```bash
MYSQL_PWD='ssi_pw' ../demo_anomaly/.venv/bin/python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1
```

**Lượt chính thức của dự án không dùng mặc định trên** mà chạy trên tmpfs, ngắn hơn: N = 10, 100, 1.000, 10.000; 1, 4 và 16 worker; warmup 15 s; đo 60 s; tổng cộng 5 lần lặp:
- Lượt gốc 3 lần (seed 42–44): `results/`.
- 2 lần chạy thêm (seed 45–46): `results_extra/`.
- Kết quả ghép 5 lần (`../merge_reps.py`): `results_5rep/all/`. Các hình nằm ở `../figures/5rep/`, bảng LaTeX ở `../tables/sibench_5rep.tex`.

```bash
../demo_anomaly/.venv/bin/python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs --warmup 15 --duration 60 --reps 3
```

Điểm dao động mạnh nhất là `pg-ssi` ở N = 10, 16 worker. Năm lần lặp chia thành hai nhóm: ba lần ở khoảng 9.700–11.300 TPS và hai lần ở khoảng 33.000–36.400 TPS. Trung vị là 11.277 TPS. Khi trích số liệu của điểm này cần ghi rõ độ dao động.

### Chạy trên tmpfs (giống cấu hình in-memory của paper, §8.1)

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
../demo_anomaly/.venv/bin/python sibench.py pg-si pg-ssi --storage tmpfs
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

- Script **từ chối chạy** nếu data directory của server mà nó kết nối tới không nằm trên tmpfs. Cách này chặn trường hợp lỡ đo nhầm server trên đĩa.
- Mỗi lượt chạy ghi thêm trường `storage` vào kết quả, kể cả khi chạy trên đĩa. Trường này gồm: data directory, loại filesystem, và các thiết lập ảnh hưởng tới chi phí commit. Với PostgreSQL là `synchronous_commit`, `fsync`, `shared_buffers`; với MySQL là `innodb_flush_log_at_trx_commit`, `sync_binlog`, `innodb_buffer_pool_size`.
- Thư mục kết quả có đuôi `-tmpfs` hoặc `-disk`.

Instance tmpfs dùng thiết lập mặc định của `initdb` / `mysqld --initialize`. Server PostgreSQL chính hiện cũng đang chạy thiết lập mặc định (`shared_buffers` 128 MB), nên hai bên tương đương. `fsync` vẫn bật, nhưng fsync trên tmpfs gần như không tốn thời gian. Nếu thiếu RAM, các trang của tmpfs vẫn có thể bị đẩy ra swap. Máy hiện còn trống khoảng 4 GB, nên với N tối đa 10.000 thì không đáng lo.

**Với MySQL:** cần cài `mysql-server` trước. Trên Ubuntu, AppArmor mặc định chặn `mysqld` ghi vào những thư mục ngoài `/var/lib/mysql`. Phải thêm đường dẫn vào profile rồi nạp lại. Bước này cần sudo, và đã được kiểm tra trên máy này với MySQL 26.10.0. Instance tmpfs chạy với binlog tắt (`log_bin = 0`) và `innodb_buffer_pool_size` 128 MB, bằng đúng `shared_buffers` của PostgreSQL:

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

Hai file dưới đây cho thấy cơ chế đứng sau các con số đo: ai phải chờ ai, và lỗi nào xuất hiện ở đâu.

- **`SSI02_SIBench_PostgreSQL_pgAdmin.sql`:** đã kiểm tra bằng cách chạy lại đúng thứ tự từng bước trên PostgreSQL 18.7, ở cả REPEATABLE READ và SERIALIZABLE. Mọi dòng `EXPECT` đều khớp.
- **`SSI02_SIBench_MySQL_Workbench.sql`:** đã kiểm tra theo cách tương tự trên MySQL 26.10.0, chạy trên instance tmpfs. Mọi dòng `EXPECT` đều khớp, kể cả số lượt chờ khóa tăng đúng 1 ở Section A và Section B. Trong Workbench, kết nối tới `127.0.0.1:3307`, user `ssi`, mật khẩu rỗng.

| Section | PostgreSQL | MySQL |
|---|---|---|
| A: U chưa commit, rồi Q | Q không phải chờ | `ac0`: Q phải chờ. `ac1`: Q không phải chờ |
| B: Q đang mở, rồi U | U không phải chờ (Q giữ `SIReadLock` ở SSI) | `ac0`: U phải chờ, vì Q giữ khóa S trên toàn bảng |
| C: hai U cùng một key | B phải chờ, rồi nhận lỗi `40001 concurrent update` và retry | B phải chờ, rồi chạy tiếp mà không báo lỗi |

## Những điểm cần biết khi đọc kết quả

- **Trên đĩa (`--storage disk`), chi phí fsync WAL che lấp chi phí của cơ chế điều khiển đồng thời.** Lượt chạy thử với PostgreSQL 18.7, đo 10 s, lặp 2 lần, lấy trung vị:

  Số liệu dưới đây lấy từ lượt chạy lại. Cột trong ngoặc là lượt chạy đầu tiên.

  | Cấu hình | Lưu trữ | TPS | p95 U |
  |---|---|---|---|
  | `pg-si`, N = 10, 1 worker | đĩa | 1.211 (1.767) | 6,01 ms (2,28 ms) |
  | `pg-si`, N = 10, 1 worker | tmpfs | 19.674 (19.016) | 0,10 ms (0,13 ms) |
  | `pg-ssi`, N = 1000, 4 worker | đĩa | 4.709 (1.849) | 1,83 ms (102,7 ms) |
  | `pg-ssi`, N = 1000, 4 worker | tmpfs | 23.717 (11.283) | 0,23 ms (0,55 ms) |

  Muốn so sánh chi phí của SSI và của khóa như Figure 4 trong paper thì dùng `--storage tmpfs`. Nếu đo cả trên đĩa thì báo cáo như một điều kiện riêng.
- **Số liệu dao động mạnh giữa các lượt chạy, kể cả trên tmpfs.** Máy vừa là client vừa là server, lại đang chạy cả các ứng dụng desktop.
  - Lượt chạy đầu tiên có một lần lặp của `pg-ssi` (N = 1000, 1 worker) chỉ đạt 562 TPS, trong khi lần lặp còn lại đạt 5.914. Lúc đó máy đang dùng 2,3 GB swap và chỉ còn 4,4 GB RAM trống. Khi chạy lại với 9,1 GB RAM trống, hai lần lặp đạt 11.980 và 12.138 TPS, xấp xỉ `pg-si`.
  - `pg-si` với N = 1000 và 4 worker đạt khoảng 32.000 TPS ở lượt đầu, nhưng chỉ khoảng 14.400 TPS ở lượt sau.

  Vì vậy các lượt chạy thử 10 s không đủ để kết luận. Bộ đo chính thức nên đo 120 s mỗi điểm, lặp 5 lần, và chạy khi máy rảnh: đóng ứng dụng nặng, không để máy dùng swap. Ngoài trung vị, nên xem thêm độ dao động giữa các lần lặp trong `runs.jsonl`.
- **Retry chạy lại ngay, không có khoảng nghỉ (backoff).** Ở `pg-ssi` với N = 10 và 4 worker, bản chạy thử ghi nhận khoảng 65 nghìn lần thử bị hủy với lỗi `rw_dependencies`, và khoảng 3.400 request U bỏ cuộc sau 10 lần retry. Đây là kết quả cần phân tích thêm, chưa phải kết luận.
- Các phần mở rộng như chuẩn hóa theo SI, Q khai báo `READ ONLY`, `DEFERRABLE`, hay quét tỷ lệ đọc/ghi **chưa có**. Sẽ bổ sung sau.

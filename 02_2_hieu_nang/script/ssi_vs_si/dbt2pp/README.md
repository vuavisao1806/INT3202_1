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

- **Đọc rồi ghi cùng một hàng thì dùng `SELECT … FOR UPDATE`.** Áp dụng cho district và stock trong New Order, customer trong Payment, new_order và orders trong Delivery. Cách viết này giống ứng dụng thông thường. Nếu không làm vậy, ở InnoDB SERIALIZABLE, khóa S của SELECT sẽ phải nâng lên X, gây deadlock giả tạo.
  - **Credit Check là ngoại lệ:** giữ đúng Hình 5.1 (SELECT thường), vì đây chính là giao dịch tạo ra anomaly.
- **New Order khóa stock theo thứ tự `(s_w_id, s_i_id)`.** Mục đích là tránh deadlock giữa các New Order với nhau.
- **PostgreSQL: mọi phiên chạy với `SET enable_seqscan = off`.** Lý do được giải thích ở mục bên dưới. Muốn tái hiện trường hợp không ép thì thêm `--pg-allow-seqscan`.
- **Mỗi lượt đo bắt đầu từ cùng một dữ liệu.** `tpcc_base` được chép sang `tpcc_run` trước mỗi lượt:
  - PostgreSQL: `CREATE DATABASE … TEMPLATE … STRATEGY FILE_COPY`, mất dưới 1 s.
  - MySQL: `CREATE TABLE … LIKE` rồi `INSERT … SELECT`, mất khoảng 10–15 s với 10 warehouse.

## Các cấu hình

| Tên | Hệ, mức cô lập | Giao dịch chỉ đọc (OS, SL) | Mốc chuẩn hóa |
|---|---|---|---|
| `pg-si` | PostgreSQL REPEATABLE READ (SI) | `BEGIN … READ ONLY` | chính nó |
| `pg-ssi` | PostgreSQL SERIALIZABLE (SSI) | `BEGIN … READ ONLY` (bật tối ưu safe snapshot) | `pg-si` |
| `pg-ssi-noro` | PostgreSQL SERIALIZABLE (SSI) | không khai báo, giống "SSI (no r/o opt.)" trong Hình 5 | `pg-si` |
| `my-rr` | InnoDB REPEATABLE READ (không serializable) | `START TRANSACTION READ ONLY` | chính nó |
| `my-ser` | InnoDB SERIALIZABLE | `START TRANSACTION READ ONLY` (vẫn lấy khóa S, xem SSI01 Section D) | `my-rr` |

`summary.csv` có hai cột chuẩn hóa:

- `norm_own_baseline`: so với mốc của chính hệ đó. Đây là đúng cách paper so SSI và S2PL với SI trên cùng một engine.
- `norm_pg_si`: so mọi cấu hình với `pg-si`. Cột này chỉ có giá trị khi `pg-si` nằm trong cùng một lần `run`. Nếu chạy PG và MySQL thành hai lần riêng như hướng dẫn bên dưới, cột này của MySQL sẽ để trống; khi đó lấy `tps` của hai file `summary.csv` rồi chia trực tiếp.

## Chỉ số

Giống `sibench.py`, thêm vài cột riêng cho DBT-2++:

- **Throughput:** `tps` là số giao dịch hoàn tất trong một giây. Một giao dịch retry rồi commit vẫn chỉ tính một lần. 1 % New Order cố ý ROLLBACK (mặt hàng không tồn tại); TPC-C tính các giao dịch này là hoàn tất.
- **Dao động:** `tps_min` và `tps_max` qua các lần lặp.
- **Tỉ lệ abort:** `abort_rate_pct` bằng số lần thử bị hủy chia tổng số lần thử, tức "serialization failure rate" theo cách paper dùng. `ser_fail_causes` tách theo nguyên nhân:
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

Cần hai instance tmpfs, khởi động bằng `../sibench/tmpfs_db.sh start`. Dùng chung venv của `../demo_anomaly`.

Mỗi hệ cần khoảng 2 GB trên `/dev/shm` (`tpcc_base` cộng `tpcc_run`). Máy có 15 GB RAM, nên chạy từng hệ một rồi xóa dữ liệu của hệ đó.

1. PostgreSQL, khoảng 85 phút: 3 cấu hình × 7 tỉ lệ × 3 lần lặp × (15 s làm nóng + 60 s đo).

   ```bash
   ../demo_anomaly/.venv/bin/python dbt2pp.py load --engine pg --warehouses 10
   ```
   ```bash
   systemd-inhibit --what=idle:sleep --who=dbt2pp --why="DBT-2++ PG" ../demo_anomaly/.venv/bin/python dbt2pp.py run pg-si pg-ssi pg-ssi-noro > results_pg.log 2>&1
   ```
   ```bash
   ../demo_anomaly/.venv/bin/python dbt2pp.py drop --engine pg
   ```

2. MySQL, khoảng 70 phút.

   ```bash
   ../demo_anomaly/.venv/bin/python dbt2pp.py load --engine my --warehouses 10
   ```
   ```bash
   systemd-inhibit --what=idle:sleep --who=dbt2pp --why="DBT-2++ MySQL" ../demo_anomaly/.venv/bin/python dbt2pp.py run my-rr my-ser > results_my.log 2>&1
   ```
   ```bash
   ../demo_anomaly/.venv/bin/python dbt2pp.py drop --engine my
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

## Hai điều phát hiện khi chạy thử (cần ghi vào báo cáo)

**1. Seq Scan trên bảng nhỏ gây abort giả của SSI.**

- **Hiện tượng:** chạy thử 2 worker trên 2 warehouse khác nhau, `pg-ssi` vẫn bị 39,5 % abort (`rw_dependencies`), gần như toàn bộ rơi vào New Order. `pg-si` cùng điều kiện chỉ 0,004 %.
- **Nguyên nhân:**
  - Bảng `district` chỉ có 10·W hàng, nằm gọn trong 1 trang, nên planner chọn Seq Scan cho cả `SELECT … WHERE d_w_id = … AND d_id = … FOR UPDATE`.
  - Seq Scan lấy SIReadLock **cấp relation**. Vì thế mọi New Order và Payment trên mọi warehouse bị coi là đã đọc lẫn nhau.
  - Đây là cùng hiện tượng đã thấy ở SIBench với N ≤ 100.
- **Sau khi đặt `enable_seqscan = off`:** tỉ lệ abort còn 0–0,15 %, khớp với mức "dưới 0,25 %" mà paper báo. InnoDB thì luôn tra theo khóa chính, nên ép PostgreSQL làm giống vậy là công bằng.
- **Tái hiện:**

  ```bash
  ../demo_anomaly/.venv/bin/python dbt2pp.py run pg-ssi --pg-allow-seqscan --quick
  ```

**2. Vì sao chọn 4 worker.**

- **Cấu hình máy:** CPU là i5-12500H, gồm 4 nhân P (8 luồng, 4,5 GHz) và 8 nhân E (3,3 GHz). Mỗi worker chiếm hai tiến trình bận: client Python và backend của server.
- **Với 4 worker:** ba lần lặp chỉ chênh nhau 3–6 %.
- **Với 8–16 worker:** kết quả nhảy lung tung. Ví dụ `pg-si` đạt 3.822 TPS với 8 worker nhưng chỉ 1.620 TPS với 10 worker. Ngoài ra, với 16 worker thì hai worker phải dùng chung một warehouse.
- **Paper:** cũng dùng 4 luồng cho cấu hình in-memory, vì đó là mức cho throughput cao nhất.

## Kết quả chính thức (2026-11-27)

Điều kiện chạy:
- 10 warehouse trên tmpfs, 4 worker.
- Mỗi điểm đo: warmup 15 s, đo 60 s, lặp 3 lần. TPS ghi trong bảng là trung vị của 3 lần.
- Thư mục kết quả: PostgreSQL ở `results/20261127-091546/`, MySQL ở `results/20261127-103601/`. Mỗi thư mục có `summary.csv`, `runs.jsonl`, `meta.json`.

### PostgreSQL (đối chiếu Hình 5a của Ports & Grittner)

Hai cột TPS lấy trung vị. Ba cột tỉ lệ lấy TPS chia cho TPS của `pg-si` ở cùng tỉ lệ RO.

| RO | `pg-si` TPS | `pg-ssi` TPS | `pg-ssi`/SI | `pg-ssi-noro`/SI | abort `pg-ssi` |
|---|---|---|---|---|---|
| 0 % | 3.224 | 3.191 | 0,990 | 0,956 | 0,14 % |
| std (7,7 %) | 3.386 | 3.300 | 0,975 | 0,983 | 0,15 % |
| 20 % | 3.504 | 3.556 | 1,015 | 1,029 | 0,20 % |
| 40 % | 4.045 | 4.150 | 1,026 | 0,993 | 0,14 % |
| 60 % | 4.631 | 4.528 | 0,978 | 1,012 | 0,13 % |
| 80 % | 5.856 | 5.584 | 0,954 | 0,914 | 0,04 % |
| 100 % | 8.941 | 9.036 | 1,011 | 0,881 | 0 |

Nhận xét:
- **`pg-ssi` so với SI** nằm trong khoảng 0,95–1,03, tức chênh không quá 5 %. Khoảng dao động giữa 3 lần lặp cũng cỡ ±3 %. Kết quả này khớp với kết luận của paper cho cấu hình in-memory: SSI chậm hơn SI tối đa khoảng 5 %.
- **Tỉ lệ abort của SSI** nằm trong khoảng 0–0,20 %, phần lớn do `rw_dependencies`. Mức này nằm dưới ngưỡng 0,25 % mà paper báo cáo. `pg-si` chỉ có abort `concurrent_update` (≤ 0,004 %). Không có request nào thất bại sau 10 lần retry.
- **Khai báo `READ ONLY` có tác dụng rõ ở tỉ lệ RO cao.** Ở 100 % RO, `pg-ssi-noro` chỉ đạt 0,88 lần SI, trong khi `pg-ssi` đạt 1,01. Lý do: giao dịch không khai báo READ ONLY vẫn phải lấy SIReadLock và tham gia theo dõi xung đột. Giao dịch READ ONLY thì được miễn nhờ tối ưu safe snapshot (paper §4). Ở 80 % RO cũng thấy xu hướng tương tự: 0,91 so với 0,95.
- **Lock waits** bằng 0 hoặc 1. **CPU** khoảng 29 %. **p95** của New Order khoảng 4 ms và của Delivery khoảng 7 ms; SI và SSI chênh nhau không đáng kể.

### MySQL / InnoDB

Cột `my-ser`/RR lấy TPS của `my-ser` chia cho TPS của `my-rr` ở cùng tỉ lệ RO. Cột `my-ser`/`pg-ssi` cũng tính theo cùng cách.

| RO | `my-rr` TPS | `my-ser` TPS | `my-ser`/RR | `my-ser`/`pg-ssi` | Lần chờ khóa RR / SER |
|---|---|---|---|---|---|
| 0 % | 1.032 | 1.076 | 1,043 | 0,34 | 354 / 349 |
| std | 1.204 | 1.306 | 1,085 | 0,40 | 343 / 366 |
| 20 % | 1.291 | 1.259 | 0,975 | 0,35 | 304 / 312 |
| 40 % | 1.491 | 1.485 | 0,996 | 0,36 | 228 / 219 |
| 60 % | 2.065 | 1.978 | 0,957 | 0,44 | 183 / 163 |
| 80 % | 2.820 | 2.749 | 0,975 | 0,49 | 79 / 85 |
| 100 % | 3.660 | 3.343 | 0,913 | 0,37 | 0 / 0 |

Nhận xét:
- **Abort bằng 0 ở cả hai cấu hình.** Một phần là nhờ các bước đọc rồi ghi trong Delivery đã dùng `FOR UPDATE`. Ngay cả ở SERIALIZABLE cũng không có deadlock nào.
- **`my-ser` gần như bằng `my-rr`** ở các mix có ghi, chênh 0,96–1,09, nằm trong mức nhiễu vì dao động giữa các lần lặp của MySQL lên tới ±10 %. Lý do là phần lớn các dòng mà TPC-C đọc rồi cũng ghi (district, stock, customer) vốn đã bị khóa X dưới cả hai mức cô lập. Khóa S thêm vào ở SERIALIZABLE chủ yếu rơi vào các bảng ít tranh chấp. Số lần chờ khóa của RR và SER vì thế gần như bằng nhau (khoảng 350 ở RO = 0). Mức chờ này đến từ khóa X trên district và stock của New Order, không đến từ khóa S.
- **Chi phí của SERIALIZABLE lộ ra ở 100 % RO.** `my-ser` đạt 0,91 lần RR, vì mọi `SELECT` trong `START TRANSACTION` phải lấy khóa S. Phía PostgreSQL thì ngược lại: `pg-ssi` có khai báo READ ONLY đạt 1,01 lần SI.
- **Ở cùng mức SERIALIZABLE, MySQL đạt khoảng 0,34–0,49 lần PostgreSQL về TPS tuyệt đối.** p95 của New Order khoảng 9–10 ms ở MySQL so với khoảng 4 ms ở PostgreSQL.
  - **Driver chỉ giải thích được một phần nhỏ.** Đo bằng vòng lặp `SELECT` với autocommit, PyMySQL tốn 24–49 µs mỗi câu lệnh, còn psycopg (bản binary) tốn 14–16 µs, tức chênh khoảng 10–33 µs. Một New Order có khoảng 45 câu lệnh, nên driver chỉ cộng thêm tối đa khoảng 1,5 ms vào mức chênh khoảng 6 ms.
  - **Phần lớn khoảng cách đến từ engine, không đến từ cơ chế SERIALIZABLE.** Bằng chứng là ở mức snapshot đã thấy khoảng cách tương tự: `my-rr`/`pg-si` = 0,32–0,48. Có thể tách TPS(`my-ser`)/TPS(`pg-ssi`) thành tích của hai thừa số. Thừa số engine là TPS(`my-rr`)/TPS(`pg-si`). Thừa số cơ chế là (`my-ser`/`my-rr`) chia cho (`pg-ssi`/`pg-si`), nằm trong khoảng 0,90–1,11. Ví dụ ở mix std: 0,396 = 0,356 × 1,11.
  - Cả hai hệ đều chạy với buffer 128 MB, fsync bật, dữ liệu trên tmpfs.

### Kết luận để đưa vào báo cáo

Trên workload TPC-C++ (ít tranh chấp, đa số đọc), cả hai cơ chế SERIALIZABLE đều tốn rất ít so với snapshot của chính hệ đó, nhưng theo hai cách khác nhau:
- **PostgreSQL SSI** gần như không chờ khóa. Đổi lại, nó abort khoảng 0,1–0,2 % số giao dịch do false positive và xung đột thật. Ở mix 100 % RO, khai báo `READ ONLY` giúp loại bỏ hoàn toàn chi phí của SSI.
- **InnoDB SERIALIZABLE** không abort. Chi phí của nó nằm ở việc lấy khóa S. Chi phí này lộ ra khi tỉ lệ giao dịch chỉ đọc cao (giảm khoảng 9 % ở 100 % RO), và lộ ra rõ hơn nhiều trên SIBench có tranh chấp cao (chậm 6–14 lần).
- **Xung đột Credit Check ↔ New Order** là một bất thường có thật. Cả hai hệ đều chặn được nó ở SERIALIZABLE, như file SSI03 minh họa.

## File thủ công từng bước

| File | Nội dung |
|---|---|
| `SSI03_Credit_Check_PostgreSQL_pgAdmin.sql` | Credit Check song song với New Order cho cùng một khách hàng. Section A (RR): anomaly, B đã được báo `BC` nhưng khách kết thúc ở `GC` dù nợ 1100 > 1000. Section B (SER): A nhận `40001` ngay ở câu UPDATE, retry thì ra `BC`. Section C (SER, A commit trước): B nhận `40001` lúc COMMIT |
| `SSI03_Credit_Check_MySQL_Workbench.sql` | Section A (RR): cùng anomaly. Section B (SER): `INSERT INTO new_order` của B bị treo vì khóa S của A trên supremum của `new_order`, rồi UPDATE của A gây deadlock `1213`. B là nạn nhân, retry thì đọc được `GC` |

Cả hai file đã được kiểm tra bằng cách chạy lại đúng thứ tự từng bước trên hai kết nối thật, với PostgreSQL 18.7 và MySQL 26.10.0 trên instance tmpfs, ngày 2026-11-27. Section B của MySQL được chạy 3 lần và lần nào cũng cho cùng kết quả.

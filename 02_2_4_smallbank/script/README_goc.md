# SmallBank: PostgreSQL SSI và InnoDB SERIALIZABLE

Benchmark thứ ba của phần II. Hai benchmark trước:
- **SIBench** (`../sibench`): micro-benchmark, tranh chấp do kích thước bảng.
- **DBT-2++** (`../dbt2pp`): TPC-C++, ít tranh chấp, mix đa số là ghi.

SmallBank nằm giữa hai benchmark trên:
- Giao dịch rất ngắn (3–6 câu lệnh).
- Có sẵn một cấu trúc nguy hiểm, nên **dưới SI xảy ra bất thường thật**.
- Mức tranh chấp được điều chỉnh bằng hotspot.

## Nguồn

| Nội dung | Nguồn |
|---|---|
| Lược đồ, 5 giao dịch, cấu trúc nguy hiểm Bal → WC → TS → Bal | Cahill 2009, §2.8.2–2.8.4 (theo Alomari và cộng sự, ICDE 2008) |
| Mix 5 loại × 20 % | Cahill 2009, §5.1.1 |
| Bất thường có giao dịch chỉ đọc (minh họa trong SSI04) | Fekete, O'Neil, O'Neil 2004 |
| Số dư ban đầu 10.000–50.000 | SmallBank của H-Store/BenchBase |

Các lựa chọn riêng của nhóm:
- **Dữ liệu và hotspot:** có 100.000 khách hàng. Với xác suất 90 %, khách hàng được chọn nằm trong H khách hàng "nóng", còn lại chọn đều trên cả bảng. Giá trị H gồm 10, 100, 1.000, 10.000 và `all` (chọn đều hoàn toàn). Bảng luôn đủ lớn để mọi câu tra theo khóa chính đều là Index Scan, nên không gặp vấn đề Seq Scan như ở DBT-2++.
- **Số tiền:** DC và WC dùng V ∈ [1, 100]. TS dùng ±[1, 100] và ROLLBACK nếu savings bị âm; trường hợp này được tính là giao dịch hoàn tất (`app_rollback`), giống cách tính TPC-C §2.4.2.3.
- **Khóa:** theo cùng quy ước với `../dbt2pp`. Nếu đọc rồi cập nhật **cùng một hàng** thì dùng `SELECT … FOR UPDATE` (TS, AMG, checking trong WC). Hàng chỉ đọc thì dùng `SELECT` thường. Nhờ vậy WC đọc savings bằng `SELECT` thường, và cạnh rw WC → TS vẫn giữ nguyên như bản gốc.

## Cấu hình

Giống `../dbt2pp`. BAL là giao dịch chỉ đọc duy nhất, chiếm 20 % mix.

| Cấu hình | Mức cô lập | BAL khai báo `READ ONLY` |
|---|---|---|
| `pg-si` | REPEATABLE READ (SI) | có |
| `pg-ssi` | SERIALIZABLE (SSI) | có |
| `pg-ssi-noro` | SERIALIZABLE (SSI) | không |
| `my-rr` | REPEATABLE READ | có |
| `my-ser` | SERIALIZABLE (mọi `SELECT` thành `FOR SHARE`) | có (InnoDB vẫn lấy khóa S) |

Thông số mỗi điểm đo: 4 worker, warmup 15 s, đo 60 s, lặp 3 lần. Mỗi lượt bắt đầu từ một bản sao mới của `smallbank_base`.

## Một điều phát hiện khi chạy thử: `deadlock_timeout` của PostgreSQL

AMG(N1, N2) khóa N1 trước rồi mới khóa N2. Vì thế AMG(N1, N2) chạy đồng thời với AMG(N2, N1) sẽ deadlock. Ở hotspot nhỏ, chuyện này xảy ra vài lần mỗi giây trên **cả hai hệ**, ở **mọi** mức cô lập.

Hai hệ xử lý deadlock khác nhau:
- **InnoDB** (`innodb_deadlock_detect=ON`) kiểm tra deadlock ngay khi một giao dịch bắt đầu chờ.
- **PostgreSQL** chỉ chạy bộ phát hiện deadlock sau khi đã chờ hết `deadlock_timeout` (mặc định 1 s). Trong 1 s đó, các giao dịch khác xếp hàng sau cũng bị kẹt theo.

Chạy thử với hot = 10 trong 10 s:

| `deadlock_timeout` | `pg-si` TPS | `pg-ssi` TPS |
|---|---|---|
| 1 s (mặc định) | ~1.900 | ~1.170 |
| 20 ms | ~12.200 | ~11.900 |

Đây là khác biệt về chính sách phát hiện deadlock, không liên quan tới SSI hay 2PL. Vì vậy `smallbank.py` mặc định đặt `deadlock_timeout = 20ms` cho các phiên PG. Muốn giữ mặc định của server thì truyền `--pg-deadlock-timeout ''`.

## Chạy

Cần hai instance tmpfs, khởi động bằng `../sibench/tmpfs_db.sh start`. Script đã cấp quyền cho `ssi` trên các database `smallbank_%`. Dùng chung venv của `../demo_anomaly`.

```bash
../demo_anomaly/.venv/bin/python smallbank.py load --engine pg
```

```bash
../demo_anomaly/.venv/bin/python smallbank.py load --engine my
```

```bash
../demo_anomaly/.venv/bin/python smallbank.py run pg-si pg-ssi pg-ssi-noro > results_pg.log 2>&1
```

```bash
../demo_anomaly/.venv/bin/python smallbank.py run my-rr my-ser > results_my.log 2>&1
```

Mỗi lần `run` tạo một thư mục `results/<thời điểm>/` chứa `summary.csv`, `runs.jsonl`, `meta.json`. Trong `summary.csv`:
- `norm_own_baseline`: TPS chia cho TPS của `pg-si` (với cấu hình PG) hoặc của `my-rr` (với cấu hình MySQL), ở cùng hotspot.
- `vs_pg_ssi`: TPS chia cho TPS của `pg-ssi`. Cột này chỉ có giá trị khi chạy cùng một lần `run` với `pg-ssi`; nếu không, phải tự chia.

## Kết quả chính thức (2026-11-27)

**Điều kiện chạy:**
- 100.000 khách hàng trên tmpfs, 4 worker.
- Mỗi điểm đo: warmup 15 s, đo 60 s, lặp 3 lần. TPS là trung vị của 3 lần.
- PostgreSQL đặt `deadlock_timeout = 20ms`.
- Thư mục kết quả: `results/20261127-123233/` (PG), `results/20261127-132912/` (MySQL).

### So sánh trực tiếp ở mức SERIALIZABLE

| Hotspot H | `pg-ssi` TPS | `my-ser` TPS | SSI / MySQL | Abort `pg-ssi` | Abort `my-ser` | Thời gian chờ khóa `my-ser` (ms / 60 s) |
|---|---|---|---|---|---|---|
| 10 | 10.272 | 6.745 | **1,52×** | 14,4 % | 0,05 % | 9.579 |
| 100 | 13.189 | 6.878 | **1,92×** | 1,6 % | 0,001 % | 927 |
| 1.000 | 15.441 | 7.153 | **2,16×** | 0,16 % | 0 | 94 |
| 10.000 | 15.850 | 7.370 | **2,15×** | 0,02 % | 0 | 10 |
| all | 14.237 | 7.158 | **1,99×** | 0,01 % | 0 | 2 |

**Nhận xét:**
- **PG SSI nhanh hơn MySQL SERIALIZABLE ở mọi mức tranh chấp.** Khoảng cách thu hẹp khi điểm nóng càng nóng: từ khoảng 2,15× ở H ≥ 1.000 xuống còn 1,52× ở H = 10. Đây đúng là xu hướng "chi phí hủy rồi làm lại so với chi phí chờ".
  - MySQL gần như không bị ảnh hưởng bởi hotspot: TPS dao động 6.745–7.370.
  - PG giảm khoảng 35 % từ H = 1.000 xuống H = 10.
- **Phần lớn abort của PG ở H = 10 không phải do SSI.** Trong khoảng 14 % abort ở H = 10, khoảng 93 % là `concurrent update`. Đây là xung đột ghi–ghi theo luật first-updater-wins, có cả ở SI: `pg-si` ở H = 10 cũng abort 14,2 %. Phần riêng của SSI (`rw_dependencies`) chỉ khoảng 1 % số lần thử.
- **InnoDB không phải chạy lại.** Nó chờ, rồi `UPDATE` trên giá trị mới nhất. Deadlock rất hiếm: khoảng 0,05 % ở H = 10, chủ yếu là AMG(N1, N2) gặp AMG(N2, N1).
- **PG có yêu cầu thất bại hẳn ở H = 10.** Trung vị khoảng 29 yêu cầu mỗi lượt trên khoảng 620.000 yêu cầu bị hủy quá 10 lần. MySQL không có yêu cầu nào như vậy.

### So với mốc của chính mỗi hệ

| Hotspot H | `pg-ssi`/SI | `pg-ssi-noro`/SI | `my-ser`/RR |
|---|---|---|---|
| 10 | 0,95 | 0,97 | 0,96 |
| 100 | 1,24 * | 1,37 * | 0,96 |
| 1.000 | 0,95 | 0,96 | 1,03 |
| 10.000 | 0,98 | 0,96 | 1,01 |
| all | 0,97 | 1,05 | 0,97 |

\* Ở H = 100, PostgreSQL dao động mạnh giữa các lần lặp (`pg-si` 9.853–13.327 TPS). Tỉ số lớn hơn 1 ở dòng này là nhiễu.

- Cả hai cơ chế SERIALIZABLE đều tốn ít, chỉ chênh vài phần trăm so với mốc của chính hệ đó.
- BAL chỉ chiếm 20 % mix và rất ngắn, nên khai báo `READ ONLY` không tạo khác biệt đo được.

### Một lần lặp bị loại khỏi phân tích

Ở `pg-ssi` H = 10, lần lặp thứ 3 chỉ đạt 3.483 TPS. Lần này trùng thời điểm mình chạy một thử nghiệm nhỏ trên cùng instance PG. Chạy lại riêng điểm này 3 lần (`results_recheck/`) cho 10.411–10.530 TPS, nên lần lặp đó được coi là bị nhiễu. Trung vị trong bảng (10.272) không đổi, vì lấy từ hai lần lặp còn lại.

## File thủ công từng bước

Bất thường của SmallBank cần **ba** phiên:
- A = WriteCheck.
- B = TransactSaving.
- C = Balance, chỉ đọc.

Nếu không có Balance thì WC và TS chạy đồng thời vẫn serializable (tương đương thứ tự WC rồi TS). Chính giao dịch chỉ đọc là thứ biến lịch chạy thành bất thường.

| File | Section A (RR) | Section B (SERIALIZABLE) |
|---|---|---|
| [SSI04_SmallBank_WriteCheck_PostgreSQL_pgAdmin.sql](SSI04_SmallBank_WriteCheck_PostgreSQL_pgAdmin.sql) | Bal báo 90 nhưng cuối cùng không bị phạt (10 / −20) | B và C chạy không phải chờ. `UPDATE` của A (pivot) bị lỗi 40001, *"Canceled on identification as a pivot, during write"*. Chạy lại thì bị phạt đúng: 10 / −21, tương đương thứ tự TS, Bal, WC |
| [SSI04_SmallBank_WriteCheck_MySQL_Workbench.sql](SSI04_SmallBank_WriteCheck_MySQL_Workbench.sql) | Cùng bất thường (10 / −20) | B phải chờ khóa S của A trên savings. C phải chờ sau yêu cầu X của B, dù C là giao dịch `READ ONLY`. Không giao dịch nào bị abort. Kết quả 10 / −20, tương đương thứ tự WC, TS, Bal |

Cả hai file đã được chạy lại từng bước trên PostgreSQL 18.7 và MySQL 26.10.0 (2026-11-27), mọi EXPECT đều khớp.

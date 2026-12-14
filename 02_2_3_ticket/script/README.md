# Case study hệ thống bán vé: SI, SSI (PostgreSQL) và 2PL (MySQL SERIALIZABLE)

Thí nghiệm của mục 2.2.3 trong báo cáo, do nhóm tự thiết kế: nhiều người cùng mua một số lượng vé có hạn, so sánh SI, SSI và 2PL.

## Thuật ngữ

| Cơ chế | Tên cấu hình trong script | Ý nghĩa |
|---|---|---|
| SI | `pg-si` | Cơ chế Snapshot isolation, tức mức cô lập `REPEATABLE READ` của PostgreSQL. |
| SSI | `pg-ssi` | Cơ chế Serializable snapshot isolation, tức mức cô lập `SERIALIZABLE` của PostgreSQL. |
| 2PL | `my-ser` | Cơ chế Lock-based (2PL kết hợp Multiversion), tức mức cô lập `SERIALIZABLE` của MySQL (InnoDB), chế độ `autocommit=0`: mỗi transaction mở bằng `START TRANSACTION`, nên mọi `SELECT` đều thành `SELECT ... FOR SHARE` và để lại khóa shared. |

- **Worker:** số transaction có thể xử lý đồng thời: 1, 4, 16, 32, 64.
- **Số yêu cầu mua:** 100.000 (tham số `--users`).
- **rw / ww:** hai phiên bản kiểm tra số vé còn lại (mục "Hai phiên bản transaction mua vé").
- **cheap / expensive:** có hay không 20 truy vấn lấy chi phí phát sinh từ `price_rule` trước khi mua.
- **Throughput (vé/s):** số vé bán được mỗi giây trong giai đoạn bán. Mỗi vé là một transaction mua commit thành công.
- **p95 latency (ms):** độ trễ p95 của các yêu cầu mua được vé, tính cả các lần thử lại.
- **Số lần abort/retry:** tổng số lần thử bị hủy trong một lượt chạy.

## Thiết kế

### Dữ liệu

| Bảng | Nội dung |
|---|---|
| `ticket_type(type, name, quota, base_price)` | 4 hạng vé: Kim cương 1.000, Vàng 5.000, Bạc 10.000, Đồng 20.000. Tổng 36.000 vé. |
| `inventory(type, remaining)` | Số vé còn lại của mỗi hạng, dùng cho ww. |
| `ticket_sale(request_id PK, type, price, worker)` + index `ix_sale_type(type)` | Các vé đã bán. |
| `price_rule(id PK, type, value)` | 50.000 quy tắc giá tĩnh, không ai ghi. Dùng cho expensive. |

### Người mua và worker

- **100.000 yêu cầu mua** xếp hàng. Mỗi yêu cầu chọn đều một hạng (25 %), nên mỗi hạng có khoảng 25.000 người muốn mua.
- **Worker:** 1, 4, 16, 32, 64. Mỗi worker là một tiến trình có một kết nối riêng, lấy lần lượt từng yêu cầu trong hàng đợi.
- Mỗi yêu cầu kết thúc bằng một trong ba kết quả:
  - **mua được**;
  - **hết vé**;
  - **thất bại**: vẫn bị hủy sau `--max-retries` lần thử lại (mặc định 10).
- Mỗi lần thử lại dùng đúng tham số cũ (cùng hạng, cùng các tra cứu giá).
- Mỗi cấu hình chạy tối đa 30 phút (`--max-run-s 1800`).

### Hai phiên bản transaction mua vé (`--mode`)

**rw** = `--mode count-insert` (xung đột đọc-ghi), **ww** = `--mode counter` (xung đột ghi-ghi).

```sql
-- rw (count-insert): đếm số vé đã bán rồi chèn
SELECT COUNT(*) FROM ticket_sale WHERE type = :t;      -- >= quota -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);

-- ww (counter): trừ số vé còn lại có điều kiện
UPDATE inventory SET remaining = remaining - 1 WHERE type = :t AND remaining > 0;  -- 0 dòng -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);
```

### Hai loại transaction theo chi phí làm lại (`--cost`)

| Loại transaction | Nội dung |
|---|---|
| cheap | chỉ 2 câu lệnh như trên |
| expensive | thêm 20 câu `SELECT value FROM price_rule WHERE id = ?` để tính giá, **trước** bước kiểm tra số vé |

### Thiết lập phiên PostgreSQL

- `enable_seqscan = off` (tắt bằng `--pg-allow-seqscan`).
- `deadlock_timeout = 20ms` (đổi bằng `--pg-deadlock-timeout`).

### Số đo

| Cột trong `summary.csv` | Ý nghĩa |
|---|---|
| `tickets_per_s_sale` | Throughput: số vé bán được chia cho `sale_phase_s` (thời điểm vé cuối cùng được bán). |
| `oversell_*` | Số vé bán vượt quota, đếm trong DB sau lượt chạy. |
| `bought` / `soldout` / `failed` | Số yêu cầu theo từng kết quả. |
| `sellout_<hạng>_s` | Thời điểm vé cuối cùng của hạng đó được bán. |
| `abort_rate_pct`, `abort_causes` | Số lần thử bị hủy chia cho tổng số lần thử; nguyên nhân theo SQLSTATE hoặc mã lỗi. |
| `wasted_ms` | Tổng thời gian của các lần thử bị hủy. |
| `lock_wait_ms` | Tổng thời gian chờ khóa. MySQL: delta của `Innodb_row_lock_time`. PostgreSQL: lấy mẫu `pg_stat_activity` mỗi 10 ms. |
| `p95_buy_ms` | p95 latency của các yêu cầu mua được, gồm cả các lần thử lại. Yêu cầu thất bại không tính. |

"Vé không bán được" không có cột riêng: lấy 36.000 trừ `bought`, hoặc xem `per_type.remaining` trong `runs.jsonl`. Latency của yêu cầu thất bại nằm ở `latency_ms.failed` trong `runs.jsonl`.

## Chạy

Cần hai instance tmpfs, khởi động bằng `../../02_2_1_sibench/script/tmpfs_db.sh start all`. Thư viện Python: `pip install -r ../../02_1_ssi_anomaly/script/requirements.txt`.

```bash
python ticket.py load --engine pg
```

```bash
python ticket.py load --engine my
```

```bash
python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000 --reps 5
```

```bash
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap,expensive --users 100000 --reps 5
```

Một số tham số khác của `run`:
- `--workers 1,4,16,32,64`.
- `--reps 3`: số lần lặp mặc định; thí nghiệm dùng `--reps 5`.
- `--prep-queries 20`: số truy vấn tra cứu ở expensive.
- `--max-retries 10`.
- `--max-run-s 1800`: thời gian chạy tối đa mỗi cấu hình.
- `--pg-deadlock-timeout 20ms`.
- `--pg-allow-seqscan`: bật lại Seq Scan.
- `--out results`: thư mục ghi kết quả.

## File thủ công từng bước

| File | Nội dung |
|---|---|
| [SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql](SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql) | **A.** SI, rw. **B.** SSI, rw. **C.** SI + `FOR UPDATE` trên `ticket_type`. **D.** SI, ww. |
| [SSI05_Ticket_Oversell_MySQL_Workbench.sql](SSI05_Ticket_Oversell_MySQL_Workbench.sql) | **A.** A chèn trước khi B đếm. **B.** Hai người cùng đếm trước. **C.** ww. |

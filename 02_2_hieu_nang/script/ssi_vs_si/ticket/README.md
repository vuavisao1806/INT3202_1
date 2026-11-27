# Bán vé: PostgreSQL SI, PostgreSQL SSI và InnoDB SERIALIZABLE

Benchmark thứ tư của phần II, do nhóm tự thiết kế. Ba benchmark trước:
- **SIBench** (`../sibench`): micro-benchmark, tranh chấp do kích thước bảng.
- **DBT-2++** (`../dbt2pp`): TPC-C++, ít tranh chấp.
- **SmallBank** (`../smallbank`): giao dịch ngắn, hotspot điều chỉnh được.

**Câu chuyện.** Một người bán vé dùng SI (`REPEATABLE READ` của PostgreSQL) thay vì SSI cho nhanh, và bị bán vượt vé. Câu hỏi đặt ra:
1. SSI sửa được lỗi đó không, và tốn bao nhiêu?
2. MySQL SERIALIZABLE có nhanh hơn SSI không, khi một điểm nóng bị rất nhiều người giành cùng lúc?

**Giả thuyết của nhóm:** MySQL có thể thắng vì nó **cho chờ** thay vì **hủy rồi làm lại**. Lợi thế này chỉ có khi chi phí làm lại lớn hơn chi phí chờ.

## Trả lời ngắn

| Câu hỏi | Kết quả đo |
|---|---|
| SI có bán vượt không? | Có, với kiểu viết `count-insert`: vượt 2 / 12 / 41 / 74 vé ở 4 / 16 / 32 / 64 worker. Với kiểu `counter` thì không, và SI giống hệt SSI. |
| SSI có sửa được không? | Có. Không lần chạy nào bán vượt. Cái giá là abort (40–79 %) và chậm hơn SI 3–14 lần ở `count-insert`. |
| MySQL thắng khi nào? | Kiểu `counter`, từ 16 worker trở lên: nhanh hơn PG 1,0–2,6× khi `cheap` và 1,9–5,3× khi `expensive` (8,1× ở 1M yêu cầu, 64 worker). Khoảng cách tăng theo chi phí làm lại, **đúng giả thuyết**. |
| MySQL thua khi nào? | Ít worker (1–4): PG nhanh hơn 1,5–2×. Kiểu `count-insert`: SSI nhanh hơn 2–6×, vì MySQL vừa chờ **vừa** deadlock (89 % số lần thử bị hủy ở 64 worker), **giả thuyết sai ở đây**. |

Lưu ý quan trọng: ở kiểu `counter`, `pg-si` và `pg-ssi` cho kết quả gần như trùng nhau. Vì vậy lợi thế của MySQL ở đây **không đến từ "2PL so với SSI"**. Nó đến từ cách xử lý xung đột ghi–ghi:
- **PostgreSQL** (RR và SER) dùng first-updater-wins: chờ người đang giữ hàng, rồi báo 40001 và bắt làm lại cả giao dịch.
- **InnoDB** chờ, rồi `UPDATE` đọc phiên bản mới nhất và chạy tiếp.

## Thiết kế

### Dữ liệu

| Bảng | Nội dung |
|---|---|
| `ticket_type(type, name, quota, base_price)` | 4 hạng: Kim cương 1.000, Vàng 5.000, Bạc 10.000, Đồng 20.000. Tổng 36.000 vé. |
| `inventory(type, remaining)` | Số vé còn lại, dùng cho kiểu `counter`. |
| `ticket_sale(request_id PK, type, price, worker)` + index `ix_sale_type(type)` | Vé đã bán. |
| `price_rule(id PK, type, value)` | 50.000 quy tắc giá tĩnh, không ai ghi. Dùng cho `cost=expensive`. |

### Người mua và worker

- **`users`** = tổng số yêu cầu mua trong hàng đợi: 100.000 hoặc 1.000.000. Mỗi yêu cầu chọn đều một hạng (25 %).
  - Với 100k yêu cầu, mỗi hạng có khoảng 25.000 người muốn mua. Hạng Đồng chỉ dư 25 % người mua.
  - Với 1M yêu cầu thì cầu gấp 28 lần cung.
- **`workers`** = số yêu cầu xử lý đồng thời: 1, 4, 16, 32, 64. Mỗi worker là một tiến trình có một kết nối riêng, lấy lần lượt từng yêu cầu trong hàng đợi.
- Mỗi yêu cầu kết thúc bằng một trong ba kết quả:
  - **mua được**;
  - **hết vé**;
  - **thất bại**: bị hủy quá 10 lần (`--max-retries 10`).
- Mỗi lần thử lại dùng đúng tham số cũ (cùng hạng, cùng các tra cứu giá).

Kịch bản 10 triệu người trong đề xuất ban đầu không chạy. Sau khi vé hết, mọi yêu cầu chỉ là "đọc thấy hết vé", nên 1M đã đủ để thấy ảnh hưởng của phần đuôi này.

### Hai kiểu viết giao dịch mua vé (`--mode`)

```sql
-- count-insert: đếm rồi chèn. Dưới SI bị bán vượt (phantom)
SELECT COUNT(*) FROM ticket_sale WHERE type = :t;      -- >= quota -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);

-- counter: giảm bộ đếm có điều kiện. Đúng ở mọi cấu hình
UPDATE inventory SET remaining = remaining - 1 WHERE type = :t AND remaining > 0;  -- 0 hàng -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);
```

- **`count-insert`:** hai người mua cùng đếm được 59 rồi cùng chèn **hai hàng khác nhau**. Hai giao dịch không ghi đè lên nhau, nên luật first-updater-wins của SI không bao giờ kích hoạt. Xung đột nằm trên vị từ "vé hạng X".
- **`counter`:** đây là cách "vật chất hóa xung đột" (materialize the conflict, Cahill 2009 §2.8.5). Xung đột trên vị từ được biến thành xung đột ghi–ghi trên một hàng có thật.
  - Không thể dùng cách "nâng cấp" (promotion, tức là ghi lại chính hàng đã đọc), vì hàng gây phantom chưa tồn tại lúc đọc.
  - `counter` cũng là cách các hệ thống bán vé thật hay dùng: một bộ đếm tồn kho cho mỗi hạng.

### Ba mức chi phí làm lại (`--cost`)

Đây là trục "độ dài giao dịch". Phần chuẩn bị nằm **trước** lúc lấy khóa, nên thời gian giữ khóa không đổi; chỉ phần việc mất đi khi bị hủy là lớn lên.

| `cost` | Giao dịch | Ý nghĩa |
|---|---|---|
| `cheap` | chỉ 2 câu lệnh như trên | Mua vé thật: giao dịch DB rất ngắn. |
| `expensive` | thêm 20 câu `SELECT value FROM price_rule WHERE id = ?` để tính giá, **trước** bước tồn kho | Hủy thì mất 20 câu đó, phải làm lại. Thời gian giữ khóa vẫn như `cheap`. |
| `pay-inside` | như `cheap`, nhưng ngủ 10 ms **sau** khi ghi, trước `COMMIT` | Gọi cổng thanh toán trong lúc giữ khóa. Đây là **anti-pattern**: hệ thống thật giữ chỗ trong một giao dịch ngắn, thanh toán bên ngoài, rồi xác nhận trong giao dịch thứ hai. Kịch bản này chỉ để xem trường hợp xấu nhất cho cách "chờ". |

### Cấu hình

| Cấu hình | Mức cô lập |
|---|---|
| `pg-si` | PostgreSQL `REPEATABLE READ` (SI) |
| `pg-ssi` | PostgreSQL `SERIALIZABLE` (SSI) |
| `my-ser` | MySQL/InnoDB `SERIALIZABLE` (mọi `SELECT` thành `FOR SHARE`) |

Không đo MySQL `REPEATABLE READ`. Đó không phải SI: `UPDATE`/`INSERT` đọc phiên bản mới nhất, nên không so được trực tiếp với SI của PostgreSQL.

### Số đo

| Cột trong `summary.csv` | Ý nghĩa |
|---|---|
| `tickets_per_s_sale` | Số vé bán được chia cho `sale_phase_s` (thời điểm vé cuối cùng được bán). **Phải đọc cùng cột "vé không bán được"**: nếu người mua bỏ cuộc thì giai đoạn bán kết thúc sớm, và tốc độ trông có vẻ cao. |
| `oversell_*` | Số vé bán vượt quota, đếm trong DB sau lượt chạy. |
| `bought` / `soldout` / `failed` | Số yêu cầu theo từng kết quả. |
| `sellout_<hạng>_s` | Thời điểm vé cuối cùng của hạng đó được bán. |
| `abort_rate_pct`, `abort_causes` | Số lần thử bị hủy chia cho tổng số lần thử; nguyên nhân theo SQLSTATE hoặc mã lỗi. |
| `wasted_ms` | Tổng thời gian của các lần thử bị hủy, tức phần việc bị vứt đi. |
| `lock_wait_ms` | Tổng thời gian chờ khóa. MySQL: delta của `Innodb_row_lock_time`. PG: lấy mẫu `pg_stat_activity` mỗi 10 ms. |
| `p95_buy_ms` | Độ trễ p95 của các yêu cầu mua được, gồm cả các lần thử lại. Yêu cầu thất bại không tính. |

"Vé không bán được" không có cột riêng: lấy 36.000 trừ `bought`, hoặc xem `per_type.remaining` trong `runs.jsonl`.

## Những điều phát hiện khi chạy thử

1. **Seq Scan trên bảng nhỏ làm SSI hủy oan.**
   - `inventory` chỉ có 4 hàng, nên planner chọn Seq Scan cho `UPDATE … WHERE type = X`.
   - Seq Scan lấy SIReadLock trên **cả bảng**, nên mua hạng Vàng "xung đột" với mua hạng Bạc.
   - Lần chạy thử `counter` có hàng chục nghìn abort `rw_dependencies`, dù không ai đọc `ticket_sale`.
   - InnoDB luôn tra theo PRIMARY KEY. Để công bằng, `ticket.py` đặt `enable_seqscan = off` cho phiên PG, giống `../dbt2pp`. Sau khi sửa, `pg-ssi` có thêm nhiều nhất 7 abort `rw_dependencies` mỗi điểm đo.
2. **`deadlock_timeout = 1 s` của PG.** Giống SmallBank: dùng `20ms`, vì InnoDB phát hiện deadlock ngay lập tức.
3. **SSI nâng khóa lên cấp cao hơn ở `count-insert`.**
   - `COUNT(*)` của một hạng quét hàng nghìn index entry. PG nâng SIReadLock lên cấp trang rồi cấp quan hệ, theo `max_pred_locks_per_relation = -2`, tức 32 trang.
   - Thử nới giới hạn này lên 100.000 (chỉ để chẩn đoán): abort ở 4 worker giảm từ 59 % xuống 40 %, số yêu cầu thất bại giảm từ 822 xuống 181. Vậy khoảng một phần ba số abort là do nâng cấp khóa, phần còn lại là xung đột thật.
   - Bộ đo chính thức dùng giá trị mặc định.
4. **SSI hết bộ nhớ chia sẻ cho predicate lock.**
   - Với `cost=expensive`, mỗi giao dịch giữ khoảng 20 SIReadLock trên `price_rule`. Khóa của giao dịch đã commit được giữ cho tới khi mọi giao dịch chạy chồng lên nó kết thúc.
   - Theo dõi `pg_locks` ở 1M yêu cầu, 16 worker: trong lúc bán có khoảng 1.000 SIReadLock. Sau khi hết vé thì lên ổn định khoảng 105.000.
   - Sức chứa mặc định là `max_pred_locks_per_transaction (64) × max_connections (100)` = 6.400 khóa, cộng phần dư của bảng băm.
   - Khi đầy, giao dịch nhận lỗi `53200 out of shared memory`. Lỗi này không phải 40001, nên ứng dụng không thử lại mà tính là **thất bại**.
   - Lưới chính thức gặp lỗi này ở: `counter expensive` 100k 4 worker (571–722 lần), `count-insert` 100k 4 worker (74–139 lần), và nặng nhất là `counter expensive` 1M (450.000–680.000 lần, gần như toàn bộ ở giai đoạn sau khi hết vé).
   - Các điểm đó được **chạy lại** với `max_pred_locks_per_transaction = 512` và `max_pred_locks_per_relation = 32`. Giá trị 32 giữ ngưỡng nâng khóa như cũ; thông số này cần khởi động lại server. Xem phần kết quả.
   - Đây là chi phí tài nguyên có thật của SSI. InnoDB cũng giữ khóa S, nhưng nhả ngay khi commit.
5. **Mốc thời gian lệch.**
   - Ở lưới chính thức, worker bắt đầu sớm hơn mốc `t0` tối đa khoảng 0,2 s. Vì vậy có vài `sellout_*` âm (−0,09 s), và mọi thời điểm đều thấp hơn thật cùng một lượng như nhau ở mọi cấu hình.
   - Lỗi đã được sửa (worker chờ tới đúng `t0`) trước khi chạy lại. Sai số này không ảnh hưởng tới các kết luận: giai đoạn bán ngắn nhất cũng dài khoảng 3,4 s.

## Kết quả (2026-11-27)

**Điều kiện chạy:**
- PostgreSQL 18.7 và MySQL 26.10.0, đều trên tmpfs, buffer 128 MB, fsync bật.
- Lặp 3 lần, lấy trung vị (`pay-inside` chỉ chạy 1 lần).
- Thư mục kết quả:

| Nhóm | Thư mục |
|---|---|
| G2, counter 100k | `results/20261127-142152/` |
| G1, count-insert 100k | `results/20261127-151025/` |
| G4, pay-inside | `results/20261127-163013/` |
| G3, 1M | `results/20261127-164642/` |
| Chạy lại `pg-ssi` sau khi nới bảng predicate lock | `results_predlock512/` |

### 1. `count-insert`: tính đúng đắn

| Worker | `pg-si` bán vượt | `pg-ssi` bán vượt | `my-ser` bán vượt |
|---|---|---|---|
| 1 | 0 | 0 | 0 |
| 4 | **2** | 0 | 0 |
| 16 | **12** | 0 | 0 |
| 32 | **41** | 0 | 0 |
| 64 | **74** | 0 | 0 |

Tốc độ bán (vé/s) và số vé không bán được:

| Worker | `pg-si` | `pg-ssi` | `my-ser` | Abort `pg-ssi` | Abort `my-ser` | Vé không bán được `pg-ssi` / `my-ser` |
|---|---|---|---|---|---|---|
| 1 | 1.074 | 826 | 225 | 0 | 0 | 0 / 0 |
| 4 | 2.633 | 834 † (chạy lại: 802) | 441 | 40,5 % | 6,8 % | 0 / 0 |
| 16 | 5.782 | 597 | 229 | 74,5 % | 58,0 % | 2.818 / 0 |
| 32 | 6.237 | 452 | 86 | 79,0 % | 82,7 % | 4.544 / 4.034 |
| 64 | 5.100 | 520 | 144 | 78,0 % | **89,1 %** | 4.027 / 4.039 |

† Có lỗi bộ nhớ predicate lock ở lưới chính thức; số chạy lại ghi trong ngoặc, chi tiết ở mục 5.

**Nhận xét:**
- **SI nhanh nhất nhưng sai.** Đây đúng là câu chuyện của người bán vé.
- **SSI đúng, và nhanh hơn MySQL 2–5×.** Nguyên nhân bên phía MySQL:
  - Ngay ở 1 worker, MySQL đã chậm hơn 3,7×. Dưới SERIALIZABLE, `COUNT(*)` là một locking read: nó lấy khóa S trên từng index entry của hạng, tức tới 20.000 khóa mỗi giao dịch với hạng Đồng.
  - Khi có tranh chấp, hai người cùng đếm thì cùng giữ khóa S trên khoảng index. Sau đó `INSERT` của mỗi người cần insert-intention lock, bị khóa S của người kia chặn, và thành deadlock (SSI05, Section B).
  - Ở 64 worker có 1,39 triệu deadlock, 41.000 yêu cầu thất bại, và có lượt chạy kéo dài tới 735 s.
- **Ở kiểu này MySQL vừa chờ vừa hủy.** Cách "chờ" không đem lại lợi ích gì, nên **giả thuyết sai** ở đây.
- **Cả hai cách đúng đều để lại vé không bán được ở 100k yêu cầu.** Lý do: người mua bỏ cuộc sau 10 lần bị hủy, trong khi hạng Đồng chỉ có khoảng 25.000 người muốn mua cho 20.000 vé.

### 2. `counter`, 100k yêu cầu: chờ so với hủy rồi làm lại

Tốc độ bán (vé/s, trung vị 3 lần):

| Worker | `cheap` `pg-si` | `cheap` `pg-ssi` | `cheap` `my-ser` | `cheap` MySQL / SSI | `expensive` `pg-si` | `expensive` `pg-ssi` | `expensive` `my-ser` | `expensive` MySQL / SSI |
|---|---|---|---|---|---|---|---|---|
| 1 | 6.027 | 5.918 | 3.755 | 0,63 | 921 | 990 | 493 | 0,50 |
| 4 | 10.490 | 10.032 | 6.332 | 0,63 | 1.342 | 1.292 † (chạy lại: 1.224) | 839 | 0,65 (chạy lại: 0,69) |
| 16 | 6.337 | 5.829 | 5.847 | **1,00** | 831 | 780 | 1.494 | **1,92** |
| 32 | 3.449 | 3.329 | 6.220 | **1,87** | 537 | 477 | 1.363 | **2,86** |
| 64 | 2.358 | 2.298 | 5.927 | **2,58** | 360 | 253 | 1.333 | **5,27** |

† Như mục 1: số chạy lại ghi trong ngoặc, chi tiết ở mục 5.

Abort, phần việc bị vứt đi và vé không bán được, ở 64 worker:

| | `cheap` `pg-ssi` | `cheap` `my-ser` | `expensive` `pg-ssi` | `expensive` `my-ser` |
|---|---|---|---|---|
| Abort | 74,7 % (gần như toàn bộ `concurrent update`) | 0 | 77,4 % | 0 |
| Yêu cầu thất bại | 12.470 | 0 | 20.077 | 0 |
| Vé không bán được | 3.237 | 0 | 5.877 | 0 |
| `wasted_ms` (việc bị vứt đi) | 779.334 | 0 | 6.724.582 | 0 |
| `lock_wait_ms` | 249.990 | 413.608 | 4.900 | 1.319.467 |
| p95 mua được (ms) | 31,7 | 20,4 | 179,4 | 73,2 |

**Nhận xét:**
- **Ở 1–4 worker PG thắng** (MySQL chỉ bằng 0,50–0,65 tốc độ của PG). Khi ít tranh chấp, chỉ còn khác biệt về tốc độ engine và driver, giống ba benchmark trước.
- **Từ 16 worker trở lên MySQL thắng**, và khoảng cách tăng theo số worker lẫn theo chi phí làm lại.
  - MySQL gần như không giảm tốc khi thêm worker (5.850–6.220 vé/s ở `cheap`). Bộ đếm tồn kho của mỗi hạng là một hàng, nên các giao dịch đơn giản là xếp hàng.
  - PG giảm mạnh. Khi người giữ hàng tồn kho commit, **cả đoàn** người đang chờ hàng đó đều nhận 40001, cùng làm lại, rồi lại chỉ có một người thắng.
- **Chia cho hệ số engine ở 1 worker** (0,63 với `cheap`, 0,50 với `expensive`), riêng phần cơ chế ở 64 worker làm MySQL nhanh hơn khoảng **4×** khi `cheap` và **10×** khi `expensive`.
- **Hủy rồi làm lại tốn hơn chờ, và càng tốn khi giao dịch càng dài.**
  - `expensive` 64 worker: PG vứt đi 6.700 s công việc. MySQL chỉ chờ tổng cộng 1.320 s, và không vứt đi gì.
  - Đây chính là điều kiện giả thuyết nêu ra.
- **`pg-si` ≈ `pg-ssi`.** Gần như mọi abort là `concurrent update`, và loại abort này SI cũng gặp. Ở kiểu `counter`, SSI không tốn thêm gì so với SI. Thứ làm PG thua là luật first-updater-wins ở mọi mức cô lập dùng snapshot. PG `READ COMMITTED` sẽ chờ rồi kiểm tra lại hàng mới nhất (EvalPlanQual) giống InnoDB, và vẫn đúng với `counter`, nhưng không được đo ở đây.
- **PG để lại vé không bán được** (3.237 vé ở `cheap`, 5.877 ở `expensive`) vì người mua bỏ cuộc sau 10 lần thử. Với người bán vé, đây là doanh thu mất, không chỉ là chậm.

### 3. `pay-inside`: giữ khóa trong lúc "thanh toán" 10 ms (1 lần)

| Worker | Cấu hình | Vé/s | Vé không bán được | Yêu cầu thất bại | Hạng Đồng bán xong (s) | p95 mua được (ms) |
|---|---|---|---|---|---|---|
| 16 | `pg-si` | 183 | 3.815 | 12.660 | 176 (chưa hết vé) | 107 |
| 16 | `pg-ssi` | 183 | 3.796 | 12.631 | 176 (chưa hết vé) | 107 |
| 16 | `my-ser` | 161 | 0 | 0 | 223 | 174 |
| 64 | `pg-si` | 249 | **12.647** | 40.943 | 94 (chưa hết vé) | 116 |
| 64 | `pg-ssi` | 249 | **12.632** | 40.886 | 94 (chưa hết vé) | 117 |
| 64 | `my-ser` | 165 | 0 | 0 | 218 | **696** |

**Nhận xét:**
- **Ở kịch bản này cột "vé/s" đánh lừa.**
  - Mỗi hạng chỉ bán được tối đa khoảng 100 vé/s (10 ms giữ khóa mỗi vé), nên hạng Đồng cần ít nhất 200 s. MySQL bán hết sau 218 s, gần mức tối ưu.
  - PG "kết thúc" sau 94 s chỉ vì một phần ba số người mua đã bỏ cuộc. Còn 12.600 vé không bán được.
- **MySQL đúng và bán hết vé, nhưng người mua phải chờ lâu.** p95 là 0,7 s ở 64 worker, vì cả hàng đợi chờ sau một người đang "thanh toán".
- Cả hai hệ đều chịu hậu quả của anti-pattern này. Cách sửa thật là không giữ khóa trong lúc thanh toán, chứ không phải đổi mức cô lập.

### 4. 1 triệu yêu cầu: cầu gấp 28 lần cung

| Kiểu | Worker | `pg-si` vé/s | `pg-ssi` vé/s | `my-ser` vé/s | MySQL / SSI | Tổng thời gian `pg-si` / `pg-ssi` / `my-ser` (s) |
|---|---|---|---|---|---|---|
| `cheap` | 16 | 6.368 | 3.710 ‡ | 6.356 | 1,71 | 21,5 / 32,0 / 43,3 |
| `cheap` | 64 | 2.210 | 2.208 | 5.854 | **2,65** | 40,0 / 40,4 / 46,7 |
| `expensive` | 16 | 792 | 751 § | 1.500 | **2,00** | 137,0 / 152,0 / 266,2 |
| `expensive` | 64 | 301 | **165** § | 1.331 | **8,07** | 286,3 / 413,2 / 334,7 |

§ Số của lần chạy lại với bảng predicate lock lớn hơn (mục 5). Lưới chính thức cho 747 và 246 vé/s, nhưng có hàng trăm nghìn yêu cầu bị lỗi bộ nhớ.
‡ PG dao động mạnh ở điểm này: `pg-ssi` 2.829–4.162; `pg-si` có một lần chỉ đạt 449. Giai đoạn bán chỉ dài khoảng 6 s, nên một lần khựng ngắn cũng làm lệch kết quả.

**Nhận xét:**
- **Tốc độ trong giai đoạn bán giống hệt ở 100k.** Xung đột chỉ phụ thuộc vào số worker, không phụ thuộc vào độ dài hàng đợi.
- **Lần này PG bán hết vé.** Có quá nhiều người mua, nên người bỏ cuộc luôn có người khác thay.
- **Tổng thời gian chủ yếu là giai đoạn "hết vé"**, lúc mỗi yêu cầu chỉ đọc thấy hết vé (`UPDATE` đổi 0 hàng). Giai đoạn này không có xung đột, nên PG nhanh hơn nhờ engine. Ví dụ `cheap` 16 worker: 21,5 s so với 43,3 s.

### 5. Chạy lại `pg-ssi` với bảng predicate lock lớn hơn

Cấu hình: `max_pred_locks_per_transaction = 512`, `max_pred_locks_per_relation = 32` (giữ ngưỡng nâng khóa như mặc định), lặp 3 lần, lấy trung vị. Thư mục: `results_predlock512/`. Không lần chạy nào gặp lỗi `53200` hay bán vượt. Sau khi chạy xong, server đã được trả về giá trị mặc định.

| Điểm đo | Lưới chính thức (mặc định): vé/s · thất bại | Chạy lại: vé/s · thất bại · abort | MySQL / SSI sau khi chạy lại |
|---|---|---|---|
| `counter` `expensive` 100k, 4 worker | 1.292 · 1.182 (571–722 do lỗi bộ nhớ) | 1.224 · 524 · 23,3 % | 0,69 |
| `count-insert` `cheap` 100k, 4 worker | 834 · 1.860 (74–139 do lỗi bộ nhớ) | 802 · 1.378 · 39,9 % | 0,55 |
| `counter` `expensive` 1M, 16 worker | 747 · 491.406 | 751 · 10.695 · 15,5 % | 2,00 |
| `counter` `expensive` 1M, 64 worker | 246 · 704.753 | **165** · 36.936 · 33,9 % | **8,07** |

`count-insert` ở lần chạy lại dao động mạnh (363–990 vé/s); trung vị vẫn gần bằng lưới chính thức.

**Nhận xét:**
- Ở 4 và 16 worker, nới bảng lock chỉ làm hết lỗi `53200`. Tốc độ bán gần như không đổi, nên các kết luận ở mục 1, 2 và 4 giữ nguyên.
- Ở 1M yêu cầu, 64 worker, SSI **chậm đi** khi không còn lỗi bộ nhớ:
  - Tốc độ giảm từ 246 xuống 165 vé/s, giai đoạn bán kéo dài từ 146 s lên 218 s. Ba lần lặp rất sát nhau (164–166 vé/s).
  - Số abort `concurrent update` tăng từ khoảng 0,98 triệu lên 1,48 triệu. `pg-si` cùng điểm này đạt 301 vé/s.
- Cách giải thích hợp lý nhất (nhóm **chưa kiểm chứng riêng**):
  - Ở lưới chính thức, nhiều yêu cầu "hết vé" bị lỗi bộ nhớ và rời đi ngay, nên bớt người tranh chấp.
  - Khi chúng chạy trọn vẹn, mỗi giao dịch SERIALIZABLE phải kiểm tra xung đột với một tập khóa của các giao dịch đã commit nhưng còn được giữ lại (khoảng 100.000 khóa). Giao dịch vì thế dài hơn, và giao dịch dài hơn lại gây thêm xung đột ghi–ghi.
- Như vậy, với giao dịch có nhiều lượt đọc và tải đồng thời cao, SSI gặp một trong hai cái giá:
  - Hoặc phải cấp bộ nhớ cho predicate lock lớn hơn nhiều so với mặc định.
  - Hoặc chịu lỗi `53200`. Lỗi này ứng dụng thường không thử lại, nên tính là thất bại.

  Đây là chi phí riêng của SSI. `pg-si` không gặp cả hai.

## Kết luận cho câu hỏi "MySQL thắng khi nào?"

Giả thuyết **đúng có điều kiện**. MySQL SERIALIZABLE nhanh hơn PostgreSQL (cả SI lẫn SSI) khi hội đủ ba điều:
1. Xung đột là **ghi–ghi trên một hàng nóng** (kiểu `counter`). Khi đó InnoDB chỉ chờ, không bao giờ hủy.
2. **Nhiều người giành cùng lúc**: từ khoảng 16 yêu cầu đồng thời trở lên cho mỗi 4 hàng nóng.
3. **Làm lại tốn hơn chờ**: lợi thế tăng từ 1,0–2,6× (`cheap`) lên 1,9–5,3× (`expensive`), dù thời gian giữ khóa không đổi. Ở 1M yêu cầu, 64 worker, lợi thế lên tới 8,1×, vì SSI còn phải trả thêm chi phí cho predicate lock (mục 5).

Ngoài ba điều đó thì PG thắng:
- **Ít tranh chấp:** PG nhanh hơn 1,5–2×. Đây là tốc độ engine, giống SIBench, DBT-2++ và SmallBank.
- **Xung đột trên vị từ (`count-insert`):** khóa S trên khoảng index của MySQL dẫn tới deadlock. MySQL vừa chờ vừa hủy, và SSI nhanh hơn 2–5×.

Về tính đúng đắn: chỉ có SI sai, và chỉ ở `count-insert`. Nếu người bán vé viết theo kiểu `counter`, SI đã đủ đúng, và SSI không tốn thêm gì. Nếu viết kiểu `count-insert`, SSI sửa được lỗi bán vượt với giá chậm hơn SI 3–14 lần, nhưng vẫn nhanh hơn MySQL SERIALIZABLE.

**Giới hạn của phép đo:**
- `--max-retries 10` quyết định số vé không bán được của PG. Nếu cho thử lại vô hạn, PG sẽ bán hết vé nhưng chậm hơn nữa.
- Không đo PG `READ COMMITTED` và `SELECT … FOR UPDATE` trên hàng tồn kho. Hai cách này chờ giống InnoDB.

## File thủ công từng bước

| File | Nội dung |
|---|---|
| [SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql](SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql) | **A.** SI `count-insert`: bán 61 vé cho 60 chỗ. **B.** SSI: `INSERT` của B bị lỗi 40001 *rw-dependencies* ngay lập tức; B thử lại thì thấy hết vé (60). **C.** Cái bẫy: SI + `FOR UPDATE` trên `ticket_type`. B có chờ, nhưng snapshot đã chụp từ trước khi chờ, nên vẫn bán 61 vé. **D.** SI `counter`: B chờ rồi nhận 40001 *concurrent update*, phải làm lại cả phần chuẩn bị; kết quả 60. |
| [SSI05_Ticket_Oversell_MySQL_Workbench.sql](SSI05_Ticket_Oversell_MySQL_Workbench.sql) | **A.** A chèn trước khi B đếm: B chờ rồi thấy 60, không ai bị hủy. **B.** Hai người cùng đếm trước: deadlock 1213, nạn nhân thử lại thì thấy hết vé (60). **C.** `counter`: B chờ rồi thấy `remaining = 0`, không lỗi, không phải làm lại gì. |

Cả hai file đã được chạy lại từng bước trên PostgreSQL 18.7 và MySQL 26.10.0 (2026-11-27), mọi EXPECT đều khớp.

## Chạy

Cần hai instance tmpfs, khởi động bằng `../sibench/tmpfs_db.sh start`. Script đã cấp quyền cho `ssi` trên các database `ticket_%`. Dùng chung venv của `../demo_anomaly`.

```bash
../demo_anomaly/.venv/bin/python ticket.py load --engine pg
```

```bash
../demo_anomaly/.venv/bin/python ticket.py load --engine my
```

```bash
../demo_anomaly/.venv/bin/python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000 > results_g2_counter.log 2>&1
```

```bash
../demo_anomaly/.venv/bin/python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap --users 100000 > results_g1_count_insert.log 2>&1
```

```bash
../demo_anomaly/.venv/bin/python ticket.py run pg-si pg-ssi my-ser --mode counter --cost pay-inside --users 100000 --workers 16,64 --reps 1 > results_g4_pay_inside.log 2>&1
```

```bash
../demo_anomaly/.venv/bin/python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 1000000 --workers 16,64 > results_g3_1M.log 2>&1
```

Một số tham số khác:
- `--prep-queries 20`: số câu tra cứu ở `expensive`.
- `--pay-ms 10`: thời gian ngủ ở `pay-inside`.
- `--max-retries 10`.
- `--pg-deadlock-timeout 20ms`.
- `--pg-allow-seqscan`: bật lại Seq Scan, để tái hiện lỗi hủy oan ở mục "phát hiện" số 1.

Lần lưới chính thức (G1–G4) mất khoảng 4 giờ 40 phút.

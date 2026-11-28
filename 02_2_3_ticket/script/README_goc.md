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
| SI có bán vượt không? | Có, với kiểu viết rw: vượt 2 / 16 / 39 / 73 vé ở 4 / 16 / 32 / 64 worker (trung vị 5 lần lặp). Với kiểu ww thì không, và SI giống hệt SSI. |
| SSI có sửa được không? | Có. Không lần chạy nào bán vượt. Cái giá là abort (30–79 %) và chậm hơn SI tới khoảng 12 lần ở rw. |
| MySQL thắng khi nào? | Kiểu ww, từ 16 worker trở lên: nhanh hơn PG 1,2–2,7× khi `cheap` và 1,9–5,8× khi `expensive` (8,0× ở 1M yêu cầu, 64 worker). Khoảng cách tăng theo chi phí làm lại, **đúng giả thuyết**. |
| MySQL thua khi nào? | Ít worker (1–4): PG nhanh hơn 1,4–2×. Kiểu rw: SSI nhanh hơn 1,1–7,7×, vì MySQL vừa chờ **vừa** deadlock (89 % số lần thử bị hủy ở 64 worker), **giả thuyết sai ở đây**. |

Lưu ý quan trọng: ở kiểu ww, `pg-si` và `pg-ssi` cho kết quả gần như trùng nhau. Vì vậy lợi thế của MySQL ở đây **không đến từ "2PL so với SSI"**. Nó đến từ cách xử lý xung đột ghi–ghi:
- **PostgreSQL** (RR và SER) dùng first-updater-wins: chờ người đang giữ hàng, rồi báo 40001 và bắt làm lại cả giao dịch.
- **InnoDB** chờ, rồi `UPDATE` đọc phiên bản mới nhất và chạy tiếp.

## Thiết kế

### Dữ liệu

| Bảng | Nội dung |
|---|---|
| `ticket_type(type, name, quota, base_price)` | 4 hạng: Kim cương 1.000, Vàng 5.000, Bạc 10.000, Đồng 20.000. Tổng 36.000 vé. |
| `inventory(type, remaining)` | Số vé còn lại, dùng cho kiểu ww. |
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

Gọi theo loại xung đột: **rw** = `--mode count-insert` (xung đột đọc–ghi), **ww** = `--mode counter` (xung đột ghi–ghi). Tên `count-insert` và `counter` chỉ còn dùng trong tham số dòng lệnh.

```sql
-- rw (count-insert): đếm rồi chèn. Dưới SI bị bán vượt (phantom)
SELECT COUNT(*) FROM ticket_sale WHERE type = :t;      -- >= quota -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);

-- ww (counter): giảm bộ đếm có điều kiện. Đúng ở mọi cấu hình
UPDATE inventory SET remaining = remaining - 1 WHERE type = :t AND remaining > 0;  -- 0 hàng -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);
```

- **rw:** hai người mua cùng đếm được 59 rồi cùng chèn **hai hàng khác nhau**. Hai giao dịch không ghi đè lên nhau, nên luật first-updater-wins của SI không bao giờ kích hoạt. Xung đột nằm trên vị từ "vé hạng X".
- **ww:** đây là cách "vật chất hóa xung đột" (materialize the conflict, Cahill 2009 §2.8.5). Xung đột trên vị từ được biến thành xung đột ghi–ghi trên một hàng có thật.
  - Không thể dùng cách "nâng cấp" (promotion, tức là ghi lại chính hàng đã đọc), vì hàng gây phantom chưa tồn tại lúc đọc.
  - ww cũng là cách các hệ thống bán vé thật hay dùng: một bộ đếm tồn kho cho mỗi hạng.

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
   - Lần chạy thử ww có hàng chục nghìn abort `rw_dependencies`, dù không ai đọc `ticket_sale`.
   - InnoDB luôn tra theo PRIMARY KEY. Để công bằng, `ticket.py` đặt `enable_seqscan = off` cho phiên PG, giống `../dbt2pp`. Sau khi sửa, `pg-ssi` có thêm nhiều nhất 7 abort `rw_dependencies` mỗi điểm đo.
2. **`deadlock_timeout = 1 s` của PG.** Giống SmallBank: dùng `20ms`, vì InnoDB phát hiện deadlock ngay lập tức.
3. **SSI nâng khóa lên cấp cao hơn ở rw.**
   - `COUNT(*)` của một hạng quét hàng nghìn index entry. PG nâng SIReadLock lên cấp trang rồi cấp quan hệ, theo `max_pred_locks_per_relation = -2`, tức 32 trang.
   - Thử nới giới hạn này lên 100.000 (chỉ để chẩn đoán): abort ở 4 worker giảm từ 59 % xuống 40 %, số yêu cầu thất bại giảm từ 822 xuống 181. Vậy khoảng một phần ba số abort là do nâng cấp khóa, phần còn lại là xung đột thật.
   - Bộ đo chính thức dùng giá trị mặc định.
4. **SSI hết bộ nhớ chia sẻ cho predicate lock.**
   - Với `cost=expensive`, mỗi giao dịch giữ khoảng 20 SIReadLock trên `price_rule`. Khóa của giao dịch đã commit được giữ cho tới khi mọi giao dịch chạy chồng lên nó kết thúc.
   - Theo dõi `pg_locks` ở 1M yêu cầu, 16 worker: trong lúc bán có khoảng 1.000 SIReadLock. Sau khi hết vé thì lên ổn định khoảng 105.000.
   - Sức chứa mặc định là `max_pred_locks_per_transaction (64) × max_connections (100)` = 6.400 khóa, cộng phần dư của bảng băm.
   - Khi đầy, giao dịch nhận lỗi `53200 out of shared memory`. Lỗi này không phải 40001, nên ứng dụng không thử lại mà tính là **thất bại**.
   - Lưới chính thức gặp lỗi này ở: ww `expensive` 100k 4 worker (571–722 lần), rw 100k 4 worker (74–139 lần), và nặng nhất là ww `expensive` 1M (khoảng 28.000–30.000 lần ở 4 worker, 450.000–710.000 lần ở 16–64 worker, gần như toàn bộ ở giai đoạn sau khi hết vé).
   - Các điểm đó được **chạy lại** với `max_pred_locks_per_transaction = 512` và `max_pred_locks_per_relation = 32`. Giá trị 32 giữ ngưỡng nâng khóa như cũ; thông số này cần khởi động lại server. Xem phần kết quả.
   - Đây là chi phí tài nguyên có thật của SSI. InnoDB cũng giữ khóa S, nhưng nhả ngay khi commit.
5. **Mốc thời gian lệch.**
   - Ở lưới chính thức, worker bắt đầu sớm hơn mốc `t0` tối đa khoảng 0,2 s. Vì vậy có vài `sellout_*` âm (−0,09 s), và mọi thời điểm đều thấp hơn thật cùng một lượng như nhau ở mọi cấu hình.
   - Lỗi đã được sửa (worker chờ tới đúng `t0`) trước khi chạy lại. Sai số này không ảnh hưởng tới các kết luận: giai đoạn bán ngắn nhất cũng dài khoảng 3,4 s.

## Kết quả (5 lần lặp)

**Điều kiện chạy:**
- PostgreSQL 18.7 và MySQL 26.10.0, đều trên tmpfs, buffer 128 MB, fsync bật.
- Mọi điểm đo lặp 5 lần, lấy trung vị. Seed 42–46: cùng seed thì PostgreSQL và MySQL nhận cùng một chuỗi yêu cầu.
- Số trong các bảng lấy từ `results_5rep/` (sinh bởi `../merge_reps.py`), ghép từ các thư mục:

| Nhóm | Lượt gốc | Chạy thêm |
|---|---|---|
| G2, ww 100k, 1–64 worker | `results/` (3 lần) | `results_extra/` (2 lần) |
| G1, rw `cheap` 100k, 1–64 worker | `results/` (3 lần) | `results_extra/` (2 lần) |
| G5, rw `expensive` 100k, 1–64 worker (predicate lock 512/32) | `results/` (3 lần) | `results_extra/` (2 lần) |
| G3, ww 1M, 16 và 64 worker | `results/` (3 lần) | `results_extra/` (2 lần) |
| G3, ww 1M, 1, 4 và 32 worker | `results/` (5 lần) | |
| G4, `pay-inside` 100k, 16 và 64 worker | `results/` (1 lần) | `results_extra/` (4 lần) |
| Chạy lại `pg-ssi` với predicate lock 512/32 (mục 5) | `results_predlock512/` | `results_predlock512_extra/` |

- Bảng LaTeX: `python3 ../latex_table_ticket.py --users 100000,1000000` (cột Loại: rw, ww; không gồm `pay-inside`). Hình: `../figures/5rep/`.

### 1. rw, `cheap`, 100k: tính đúng đắn

| Worker | `pg-si` bán vượt | `pg-ssi` bán vượt | `my-ser` bán vượt |
|---|---|---|---|
| 1 | 0 | 0 | 0 |
| 4 | **2** | 0 | 0 |
| 16 | **16** | 0 | 0 |
| 32 | **39** | 0 | 0 |
| 64 | **73** | 0 | 0 |

Tốc độ bán (vé/s) và số vé không bán được:

| Worker | `pg-si` | `pg-ssi` | `my-ser` | SSI / MySQL | Abort `pg-ssi` | Abort `my-ser` | Vé không bán được `pg-ssi` / `my-ser` |
|---|---|---|---|---|---|---|---|
| 1 | 1.062 | 814 | 226 | 3,6× | 0 | 0 | 0 / 0 |
| 4 | 2.842 | 821 † (chạy lại: 830) | 440 | 1,9× | 40,5 % | 6,7 % | 0 / 0 |
| 16 | 6.015 | 597 | 229 | 2,6× | 75,4 % | 58,0 % | 3.182 / 0 |
| 32 | 6.237 | 507 | 98 | 5,2× | 78,2 % | 91,5 % | 4.146 / 4.034 |
| 64 | 5.100 | 514 | 67 | **7,7×** | 77,8 % | **89,1 %** | 4.027 / 3.696 |

† Lưới mặc định gặp 30–139 lỗi bộ nhớ predicate lock mỗi lượt; số chạy lại với 512/32 ghi trong ngoặc, chi tiết ở mục 5.

**Nhận xét:**
- **SI nhanh nhất nhưng sai.** Đây đúng là câu chuyện của người bán vé.
- **SSI đúng, và nhanh hơn MySQL 1,9–7,7×.** Nguyên nhân bên phía MySQL:
  - Ngay ở 1 worker, MySQL đã chậm hơn 3,6×. Dưới SERIALIZABLE, `COUNT(*)` là một locking read: nó lấy khóa S trên từng index entry của hạng, tức tới 20.000 khóa mỗi giao dịch với hạng Đồng.
  - Khi có tranh chấp, hai người cùng đếm thì cùng giữ khóa S trên khoảng index, kể cả gap lock `S,GAP` ở cuối khoảng. Sau đó `INSERT` của mỗi người cần insert-intention lock vào đúng khoảng trống đó, bị gap lock của người kia chặn, và thành deadlock. Đã kiểm chứng bằng `performance_schema.data_locks` (SSI05, Section B).
  - Ở 64 worker có 2,3 triệu deadlock và 41.274 yêu cầu thất bại mỗi lượt (trung vị). Tốc độ của MySQL ở 32–64 worker dao động rất mạnh giữa các lần lặp (43–193 vé/s).
- **Ở kiểu này MySQL vừa chờ vừa hủy.** Cách "chờ" không đem lại lợi ích gì, nên **giả thuyết sai** ở đây.
- **Cả hai cách đúng đều để lại vé không bán được ở 100k yêu cầu.** Lý do: người mua bỏ cuộc sau 10 lần bị hủy, trong khi hạng Đồng chỉ có khoảng 25.000 người muốn mua cho 20.000 vé.

### 2. ww, 100k yêu cầu: chờ so với hủy rồi làm lại

Tốc độ bán (vé/s):

| Worker | `cheap` `pg-si` | `cheap` `pg-ssi` | `cheap` `my-ser` | `cheap` MySQL / SSI | `expensive` `pg-si` | `expensive` `pg-ssi` | `expensive` `my-ser` | `expensive` MySQL / SSI |
|---|---|---|---|---|---|---|---|---|
| 1 | 6.027 | 6.093 | 3.808 | 0,63 | 1.017 | 980 | 493 | 0,50 |
| 4 | 10.332 | 10.028 | 6.034 | 0,60 | 1.335 | 1.201 † (chạy lại: 1.224) | 850 | 0,69 |
| 16 | 6.335 | 5.080 | 6.093 | **1,20** | 831 | 777 | 1.488 | **1,92** |
| 32 | 3.458 | 3.508 | 6.188 | **1,76** | 531 | 479 | 1.363 | **2,85** |
| 64 | 2.358 | 2.298 | 5.915 | **2,57** | 326 | 230 | 1.333 | **5,78** |

† Lưới mặc định gặp 567–771 lỗi bộ nhớ predicate lock mỗi lượt; tỉ số dùng số chạy lại (mục 5).

Abort, phần việc bị vứt đi và vé không bán được, ở 64 worker:

| | `cheap` `pg-ssi` | `cheap` `my-ser` | `expensive` `pg-ssi` | `expensive` `my-ser` |
|---|---|---|---|---|
| Abort | 75,2 % (gần như toàn bộ `concurrent update`) | 0 | 78,9 % | 0 |
| Yêu cầu thất bại | 13.025 | 0 | 21.609 | 0 |
| Vé không bán được | 3.259 | 0 | 6.435 | 0 |
| `wasted_ms` (việc bị vứt đi) | 782.522 | 0 | 7.156.125 | 0 |
| `lock_wait_ms` | 249.990 | 417.233 | 5.640 | 1.310.425 |
| p95 mua được (ms) | 31,6 | 20,5 | 183,7 | 72,8 |

**Nhận xét:**
- **Ở 1–4 worker PG thắng** (MySQL chỉ bằng 0,50–0,69 tốc độ của PG). Khi ít tranh chấp, chỉ còn khác biệt về tốc độ engine và driver, giống ba benchmark trước.
- **Từ 16 worker trở lên MySQL thắng**, và khoảng cách tăng theo số worker lẫn theo chi phí làm lại.
  - MySQL gần như không giảm tốc khi thêm worker (6.034–6.188 vé/s ở `cheap`, 4–64 worker). Bộ đếm tồn kho của mỗi hạng là một hàng, nên các giao dịch đơn giản là xếp hàng.
  - PG giảm mạnh. Khi người giữ hàng tồn kho commit, **cả đoàn** người đang chờ hàng đó đều nhận 40001, cùng làm lại, rồi lại chỉ có một người thắng.
- **Chia cho hệ số engine ở 1 worker** (0,63 với `cheap`, 0,50 với `expensive`), riêng phần cơ chế ở 64 worker làm MySQL nhanh hơn khoảng **4×** khi `cheap` và **12×** khi `expensive`.
- **Hủy rồi làm lại tốn hơn chờ, và càng tốn khi giao dịch càng dài.**
  - `expensive` 64 worker: PG vứt đi 7.156 s công việc. MySQL chỉ chờ tổng cộng 1.310 s, và không vứt đi gì.
  - Đây chính là điều kiện giả thuyết nêu ra.
- **`pg-si` ≈ `pg-ssi`.** Gần như mọi abort là `concurrent update`, và loại abort này SI cũng gặp. Ở kiểu ww, SSI không tốn thêm gì đáng kể so với SI. Thứ làm PG thua là luật first-updater-wins ở mọi mức cô lập dùng snapshot. PG `READ COMMITTED` sẽ chờ rồi kiểm tra lại hàng mới nhất (EvalPlanQual) giống InnoDB, và vẫn đúng với ww, nhưng không được đo ở đây.
- **PG để lại vé không bán được** (3.259 vé ở `cheap`, 6.435 ở `expensive`) vì người mua bỏ cuộc sau 10 lần thử. Với người bán vé, đây là doanh thu mất, không chỉ là chậm.

### 3. `pay-inside`: giữ khóa trong lúc "thanh toán" 10 ms (phụ, không đưa vào bảng và hình chính)

Chỉ chạy ở 16 và 64 worker, 5 lần lặp. Lượt bổ sung 1, 4 và 32 worker đã bị bỏ.

| Worker | Cấu hình | Vé/s | Vé không bán được | Yêu cầu thất bại | Hạng Đồng bán xong (s) | p95 mua được (ms) |
|---|---|---|---|---|---|---|
| 16 | `pg-si` | 183 | 3.878 | 12.651 | 175 (chưa hết vé) | 107 |
| 16 | `pg-ssi` | 183 | 3.869 | 12.604 | 175 (chưa hết vé) | 107 |
| 16 | `my-ser` | 161 | 0 | 0 | 223 | 175 |
| 64 | `pg-si` | 250 | **12.629** | 40.651 | 94 (chưa hết vé) | 116 |
| 64 | `pg-ssi` | 249 | **12.599** | 40.653 | 94 (chưa hết vé) | 116 |
| 64 | `my-ser` | 165 | 0 | 0 | 218 | **699** |

**Nhận xét:**
- **Ở kịch bản này cột "vé/s" đánh lừa.**
  - Mỗi hạng chỉ bán được tối đa khoảng 100 vé/s (10 ms giữ khóa mỗi vé), nên hạng Đồng cần ít nhất 200 s. MySQL bán hết sau 218 s, gần mức tối ưu.
  - PG "kết thúc" sau 94 s chỉ vì một phần ba số người mua đã bỏ cuộc. Còn khoảng 12.600 vé không bán được.
- **MySQL đúng và bán hết vé, nhưng người mua phải chờ lâu.** p95 là 0,7 s ở 64 worker, vì cả hàng đợi chờ sau một người đang "thanh toán".
- Cả hai hệ đều chịu hậu quả của anti-pattern này. Cách sửa thật là không giữ khóa trong lúc thanh toán, chứ không phải đổi mức cô lập.

### 4. ww, 1 triệu yêu cầu: cầu gấp 28 lần cung

| Kiểu | Worker | `pg-si` vé/s | `pg-ssi` vé/s | `my-ser` vé/s | MySQL / SSI | Tổng thời gian `pg-si` / `pg-ssi` / `my-ser` (s) |
|---|---|---|---|---|---|---|
| `cheap` | 1 | 6.286 | 6.709 | 4.195 | 0,63 | 58,4 / 57,7 / 77,1 |
| `cheap` | 4 | 10.769 | 10.645 | 6.356 | 0,60 | 25,8 / 26,1 / 42,4 |
| `cheap` | 16 | 6.368 | 3.710 ‡ | 5.696 | **1,54** | 20,4 / 39,7 / 47,2 |
| `cheap` | 32 | 3.536 | 3.469 | 6.106 | **1,76** | 26,6 / 27,5 / 43,4 |
| `cheap` | 64 | 2.164 | 2.208 | 5.850 | **2,65** | 42,1 / 40,5 / 46,5 |
| `expensive` | 1 | 1.070 | 1.018 § | 510 | 0,50 | 423,2 / 421,7 / 836,7 |
| `expensive` | 4 | 1.301 | 1.364 § | 850 | 0,62 | 209,4 / 204,7 / 442,8 |
| `expensive` | 16 | 792 | 753 § | 1.500 | **1,99** | 137,0 / 151,1 / 266,2 |
| `expensive` | 32 | 484 | 418 § | 1.362 | **3,25** | 186,6 / 213,2 / 295,6 |
| `expensive` | 64 | 288 | **166** § | 1.331 | **8,01** | 291,8 / 412,4 / 334,5 |

§ Số của lần chạy lại với bảng predicate lock lớn hơn (mục 5). Ở 4–64 worker, lưới mặc định gặp từ khoảng 29.000 tới gần 700.000 lỗi bộ nhớ mỗi lượt.
‡ PG dao động mạnh ở điểm này: `pg-ssi` 2.466–5.836; `pg-si` 449–6.564. Giai đoạn bán chỉ dài khoảng 6 s, nên một lần khựng ngắn cũng làm lệch kết quả.

**Nhận xét:**
- **Tốc độ trong giai đoạn bán gần như giống hệt ở 100k.** PG thắng ở 1–4 worker, MySQL thắng từ 16 worker, và tỉ số MySQL / SSI ở từng mức worker xấp xỉ mục 2. Xung đột chỉ phụ thuộc vào số worker, không phụ thuộc vào độ dài hàng đợi.
- **Lần này PG bán hết vé.** Có quá nhiều người mua, nên người bỏ cuộc luôn có người khác thay.
- **Tổng thời gian chủ yếu là giai đoạn "hết vé"**, lúc mỗi yêu cầu chỉ đọc thấy hết vé (`UPDATE` đổi 0 hàng). Giai đoạn này không có xung đột, nên PG nhanh hơn nhờ engine. Ví dụ `cheap` 16 worker: 20,4 s so với 47,2 s.
- **Điểm `expensive` 64 worker là nơi khoảng cách lớn nhất (8,0×):** SSI còn chịu thêm chi phí predicate lock (mục 5), nên chậm hơn cả SI (166 so với 288 vé/s).

### 5. Chạy lại `pg-ssi` với bảng predicate lock lớn hơn

Cấu hình: `max_pred_locks_per_transaction = 512`, `max_pred_locks_per_relation = 32` (giữ ngưỡng nâng khóa như mặc định), lặp 5 lần, lấy trung vị. Thư mục: `results_predlock512/` và `results_predlock512_extra/`. Không lần chạy nào gặp lỗi `53200` hay bán vượt. Sau khi chạy xong, server đã được trả về giá trị mặc định (64/−2). Lưới rw `expensive` (mục 6) chạy toàn bộ với 512/32 ngay từ đầu nên không nằm trong bảng này.

| Điểm đo | Lưới mặc định: vé/s · thất bại (lỗi `53200` mỗi lượt) | Chạy lại: vé/s · thất bại · abort | MySQL / SSI sau khi chạy lại |
|---|---|---|---|
| rw `cheap` 100k, 4 worker | 821 · 1.860 (30–139) | 830 · 1.598 · 40,5 % | 0,53 |
| ww `expensive` 100k, 4 worker | 1.201 · 1.182 (567–771) | 1.224 · 555 · 23,3 % | 0,69 |
| ww `expensive` 1M, 1 worker | 959 · 0 (0) | 1.018 · 0 · 0 | 0,50 |
| ww `expensive` 1M, 4 worker | 1.190 · 29.581 (28.299–29.767) | 1.364 · 646 · 2,9 % | 0,62 |
| ww `expensive` 1M, 16 worker | 749 · 491.406 (447.226–621.491) | 753 · 10.631 · 15,5 % | 1,99 |
| ww `expensive` 1M, 32 worker | 435 · 722.122 (580.036–714.101) | 418 · 19.852 · 22,5 % | 3,25 |
| ww `expensive` 1M, 64 worker | 222 · 687.122 (616.690–683.356) | **166** · 36.905 · 33,8 % | **8,01** |

rw ở lần chạy lại dao động mạnh (363–990 vé/s); trung vị vẫn gần bằng lưới mặc định.

**Nhận xét:**
- Ở 1–16 worker, nới bảng lock chỉ làm hết lỗi `53200`. Tốc độ bán gần như không đổi hoặc tăng nhẹ, nên các kết luận ở mục 1, 2 và 4 giữ nguyên.
- Ở 1M yêu cầu, 32 và 64 worker, SSI **chậm đi** khi không còn lỗi bộ nhớ:
  - 64 worker: tốc độ giảm từ 222 xuống 166 vé/s, giai đoạn bán kéo dài thêm. Năm lần lặp rất sát nhau (164–171 vé/s). `pg-si` cùng điểm này đạt 288 vé/s.
  - Số abort `concurrent update` tăng từ khoảng 1,9 triệu lên 2,4 triệu.
- Cách giải thích hợp lý nhất (nhóm **chưa kiểm chứng riêng**):
  - Ở lưới mặc định, nhiều yêu cầu "hết vé" bị lỗi bộ nhớ và rời đi ngay, nên bớt người tranh chấp.
  - Khi chúng chạy trọn vẹn, mỗi giao dịch SERIALIZABLE phải kiểm tra xung đột với một tập khóa của các giao dịch đã commit nhưng còn được giữ lại (khoảng 100.000 khóa). Giao dịch vì thế dài hơn, và giao dịch dài hơn lại gây thêm xung đột ghi–ghi.
- Như vậy, với giao dịch có nhiều lượt đọc và tải đồng thời cao, SSI gặp một trong hai cái giá:
  - Hoặc phải cấp bộ nhớ cho predicate lock lớn hơn nhiều so với mặc định.
  - Hoặc chịu lỗi `53200`. Lỗi này ứng dụng thường không thử lại, nên tính là thất bại.

  Đây là chi phí riêng của SSI. `pg-si` không gặp cả hai.

### 6. rw `expensive`, 100k: SSI hủy vì rw và làm lại đắt

Đây là phép đo gần nhất với giả thuyết "SSI hủy vì rw + làm lại đắt". Ở kiểu rw, abort của `pg-ssi` **100 % là `rw_dependencies`** (không có `concurrent update`, vì không ai sửa chung một hàng). Mỗi lần làm lại phải chạy lại 20 lượt tra cứu chuẩn bị. Lưới này chạy với bảng predicate lock nới rộng như mục 5 (512/32), không lần nào gặp lỗi `53200`; sau khi chạy xong server đã được trả về mặc định (64/−2). Năm lần lặp rất sát nhau (ví dụ `pg-ssi` 16 worker: 330–354 vé/s).

| Worker | `pg-si` vé/s (bán vượt) | `pg-ssi` vé/s | `my-ser` vé/s | SSI / MySQL `expensive` | SSI / MySQL `cheap` (mục 1) |
|---|---|---|---|---|---|
| 1 | 571 (0) | 497 | 177 | 2,8× | 3,6× |
| 4 | 1.296 (**2**) | 574 | 361 | 1,6× | 1,9× |
| 16 | 2.695 (**13**) | 334 | 299 | **1,12×** | 2,6× |
| 32 | 2.390 (**34**) | 236 | 81 | 2,9× | 5,2× |
| 64 | 1.723 (**71**) | 224 | 48 | 4,7× | 7,7× |

| Worker | Abort `pg-ssi` / `my-ser` | Yêu cầu thất bại `pg-ssi` / `my-ser` | Vé không bán được `pg-ssi` / `my-ser` | Việc bị vứt đi `pg-ssi` / `my-ser` (s) | Chờ khóa `my-ser` (s) |
|---|---|---|---|---|---|
| 4 | 29,9 % / 1,6 % | 695 / 0 | 0 / 0 | 126 / 13 | 12 |
| 16 | 70,0 % / 22,6 % | 10.520 / 295 | 2.402 / 0 | 1.238 / 751 | 300 |
| 32 | 77,0 % / 78,9 % | 16.299 / 24.614 | 4.524 / 4.322 | 3.561 / 10.903 | 3.937 |
| 64 | 77,9 % / 82,4 % | 16.398 / 28.905 | 4.486 / 3.774 | 7.452 / 40.758 | 19.449 |

Abort của `my-ser` gần như toàn bộ là deadlock (1213); ở 64 worker có 1,68 triệu deadlock và lượt chạy dài khoảng 660 s.

**Nhận xét:**
- **Làm lại đắt có làm SSI thiệt hơn.** Khoảng cách với MySQL thu hẹp ở 1–16 worker (ở 16 worker chỉ còn 1,12×, sát nhất trong mọi phép đo rw). SSI đạt đỉnh ở 4 worker rồi giảm dần, CPU 95–98 % chủ yếu để làm lại việc bị hủy. Ở 16 worker SSI để lại 2.402 vé không bán được, MySQL bán hết.
- **Nhưng MySQL vẫn không thắng ở điểm nào.** Hai người cùng đếm tạo chu trình rw hai giao dịch; dưới 2PL chu trình này luôn thành deadlock, nên MySQL cũng phải hủy rồi làm lại, cũng phải trả "làm lại đắt". Từ 32 worker trở lên deadlock bùng nổ: MySQL vứt đi 40.758 s công việc ở 64 worker, gấp 5,5 lần SSI, và khoảng cách lại nới ra (4,7×).
- **Kết luận cho giả thuyết:** khi SSI hủy vì rw trong chu trình hai giao dịch, MySQL không "chỉ chờ" được, nên giả thuyết không đứng được ở kịch bản này. Muốn thấy MySQL thắng nhờ chờ trong khi SSI hủy vì rw, cần cấu trúc ba giao dịch không có chu trình chờ (kiểu SSI04, hay SIBench N = 10 với 16 worker).

## Kết luận cho câu hỏi "MySQL thắng khi nào?"

Giả thuyết **đúng có điều kiện**. MySQL SERIALIZABLE nhanh hơn PostgreSQL (cả SI lẫn SSI) khi hội đủ ba điều:
1. Xung đột là **ghi–ghi trên một hàng nóng** (kiểu ww). Khi đó InnoDB chỉ chờ, không bao giờ hủy.
2. **Nhiều người giành cùng lúc**: từ khoảng 16 yêu cầu đồng thời trở lên cho mỗi 4 hàng nóng.
3. **Làm lại tốn hơn chờ**: lợi thế tăng từ 1,2–2,6× (`cheap`) lên 1,9–5,8× (`expensive`) ở 100k yêu cầu, dù thời gian giữ khóa không đổi. Ở 1M yêu cầu, lợi thế là 1,5–2,7× (`cheap`) và 2,0–8,0× (`expensive`); điểm 8,0× ở 64 worker còn có thêm chi phí predicate lock của SSI (mục 5).

Ngoài ba điều đó thì PG thắng:
- **Ít tranh chấp (1–4 worker):** PG nhanh hơn 1,4–2×, ở cả 100k lẫn 1M. Đây là tốc độ engine, giống SIBench, DBT-2++ và SmallBank.
- **Xung đột trên vị từ (rw):** khóa S và gap lock trên khoảng index của MySQL dẫn tới deadlock. MySQL vừa chờ vừa hủy, và SSI nhanh hơn 1,9–7,7× (`cheap`) hoặc 1,1–4,7× (`expensive`, mục 6). Làm lại đắt thu hẹp khoảng cách nhưng không đảo chiều.

Về tính đúng đắn: chỉ có SI sai, và chỉ ở rw. Nếu người bán vé viết theo kiểu ww, SI đã đủ đúng, và SSI không tốn thêm gì đáng kể. Nếu viết kiểu rw, SSI sửa được lỗi bán vượt với giá chậm hơn SI tới khoảng 12 lần (8–12 lần từ 16 worker trở lên), nhưng vẫn nhanh hơn MySQL SERIALIZABLE.

**Giới hạn của phép đo:**
- `--max-retries 10` quyết định số vé không bán được của PG. Nếu cho thử lại vô hạn, PG sẽ bán hết vé nhưng chậm hơn nữa.
- Không đo PG `READ COMMITTED` và `SELECT … FOR UPDATE` trên hàng tồn kho. Hai cách này chờ giống InnoDB.

## File thủ công từng bước

| File | Nội dung |
|---|---|
| [SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql](SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql) | **A.** SI rw: bán 61 vé cho 60 chỗ. **B.** SSI: `INSERT` của B bị lỗi 40001 *rw-dependencies* ngay lập tức; B thử lại thì thấy hết vé (60). **C.** Cái bẫy: SI + `FOR UPDATE` trên `ticket_type`. B có chờ, nhưng snapshot đã chụp từ trước khi chờ, nên vẫn bán 61 vé. **D.** SI ww: B chờ rồi nhận 40001 *concurrent update*, phải làm lại cả phần chuẩn bị; kết quả 60. |
| [SSI05_Ticket_Oversell_MySQL_Workbench.sql](SSI05_Ticket_Oversell_MySQL_Workbench.sql) | **A.** A chèn trước khi B đếm: B chờ rồi thấy 60, không ai bị hủy. **B.** Hai người cùng đếm trước: deadlock 1213, nạn nhân thử lại thì thấy hết vé (60). **C.** ww: B chờ rồi thấy `remaining = 0`, không lỗi, không phải làm lại gì. |

Cả hai file đã được chạy lại từng bước trên PostgreSQL 18.7 và MySQL 26.10.0, mọi EXPECT đều khớp.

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

Lượt 3 lần lặp ở trên được bổ sung thêm 2 lần (seed 45, `--out results_extra`, xem `../run_extra_reps.sh`) để đủ 5 lần lặp. G3 ở 1, 4 và 32 worker chạy thẳng 5 lần (`../run_g3g4_more_workers.sh`, bước G4 của script này đã bị bỏ). Ghép bằng `../merge_reps.py`.

Một số tham số khác:
- `--prep-queries 20`: số câu tra cứu ở `expensive`.
- `--pay-ms 10`: thời gian ngủ ở `pay-inside`.
- `--max-retries 10`.
- `--pg-deadlock-timeout 20ms`.
- `--pg-allow-seqscan`: bật lại Seq Scan, để tái hiện lỗi hủy oan ở mục "phát hiện" số 1.

Lần lưới chính thức (G1–G4, 3 lần lặp) mất khoảng 4 giờ 40 phút. Hai lần lặp bổ sung mất khoảng 5 giờ; G3 ở 1, 4 và 32 worker (5 lần lặp) cùng lượt chạy lại `pg-ssi` với 512/32 mất khoảng 6 giờ 15 phút.

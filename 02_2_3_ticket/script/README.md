# Case study hệ thống bán vé: SI, SSI (PostgreSQL) và 2PL (MySQL SERIALIZABLE)

Thí nghiệm của mục 2.2.3 trong báo cáo, do nhóm tự thiết kế.

**Câu chuyện.** Ban tổ chức dùng SI (`REPEATABLE READ` của PostgreSQL) thay vì SSI cho nhanh, và bị bán vượt vé. Câu hỏi đặt ra:
1. SSI sửa được lỗi đó không, và tốn bao nhiêu?
2. MySQL SERIALIZABLE (2PL) có nhanh hơn SSI không, khi một điểm nóng bị rất nhiều người giành cùng lúc?

**Giả thuyết của nhóm:** 2PL có thể thắng vì nó **cho chờ** thay vì **hủy rồi làm lại**. Lợi thế này chỉ có khi chi phí làm lại lớn hơn chi phí chờ.

## Thuật ngữ

Cùng thuật ngữ với báo cáo:

| Trong báo cáo | Tên cấu hình trong script và kết quả | Ý nghĩa |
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

## Trả lời ngắn

| Câu hỏi | Kết quả đo (trung vị 5 lần lặp) |
|---|---|
| SI có bán vượt không? | Có, với rw: vượt 2 / 16 / 39 / 73 vé (cheap) và 2 / 13 / 34 / 71 vé (expensive) ở 4 / 16 / 32 / 64 worker. Với ww thì không, và SI gần như trùng SSI. |
| SSI có sửa được không? | Có. Không lần chạy nào bán vượt. Cái giá là abort (30–78 % số lần thử ở rw, từ 4 worker trở lên) và chậm hơn SI tới khoảng 12 lần ở rw. |
| 2PL thắng khi nào? | ww, từ 16 worker trở lên: nhanh hơn SSI 1,2–2,6 lần với cheap và 1,9–5,8 lần với expensive. Khoảng cách tăng theo chi phí làm lại, **đúng giả thuyết**. |
| 2PL thua khi nào? | Ít worker (1–4): PostgreSQL nhanh hơn 1,4–2 lần. rw: SSI nhanh hơn 1,1–7,7 lần, vì 2PL vừa chờ **vừa** deadlock (tới 92 % số lần thử bị hủy), **giả thuyết sai ở đây**. |

Lưu ý quan trọng: ở ww, SI và SSI cho kết quả gần như trùng nhau. Vì vậy lợi thế của 2PL ở đây **không đến từ "2PL so với SSI"**. Nó đến từ cách xử lý xung đột ghi-ghi:
- **PostgreSQL** (cả SI lẫn SSI) dùng first-updater-wins: transaction đến sau chờ transaction đang giữ dòng; khi bên kia commit thì câu `UPDATE` của nó nhận lỗi 40001 và phải làm lại cả transaction.
- **MySQL (InnoDB)** chờ, rồi `UPDATE` đọc phiên bản mới nhất và chạy tiếp.

## Thiết kế

### Dữ liệu

| Bảng | Nội dung |
|---|---|
| `ticket_type(type, name, quota, base_price)` | 4 hạng vé: Kim cương 1.000, Vàng 5.000, Bạc 10.000, Đồng 20.000. Tổng 36.000 vé. |
| `inventory(type, remaining)` | Số vé còn lại của mỗi hạng, dùng cho ww. |
| `ticket_sale(request_id PK, type, price, worker)` + index `ix_sale_type(type)` | Các vé đã bán. |
| `price_rule(id PK, type, value)` | 50.000 quy tắc giá tĩnh, không ai ghi. Dùng cho expensive. |

### Người mua và worker

- **100.000 yêu cầu mua** xếp hàng. Mỗi yêu cầu chọn đều một hạng (25 %), nên mỗi hạng có khoảng 25.000 người muốn mua; hạng Đồng chỉ dư 25 % người mua.
- **Worker:** 1, 4, 16, 32, 64. Mỗi worker là một tiến trình có một kết nối riêng, lấy lần lượt từng yêu cầu trong hàng đợi.
- Mỗi yêu cầu kết thúc bằng một trong ba kết quả:
  - **mua được**;
  - **hết vé**;
  - **thất bại**: vẫn bị hủy sau 10 lần thử lại (`--max-retries 10`).
- Mỗi lần thử lại dùng đúng tham số cũ (cùng hạng, cùng các tra cứu giá).
- Mỗi cấu hình chạy tối đa 30 phút (`--max-run-s 1800`); không lượt nào chạm giới hạn này.

### Hai phiên bản transaction mua vé (`--mode`)

Gọi theo loại xung đột: **rw** = `--mode count-insert` (xung đột đọc-ghi), **ww** = `--mode counter` (xung đột ghi-ghi). Tên `count-insert` và `counter` chỉ còn dùng trong tham số dòng lệnh.

```sql
-- rw (count-insert): đếm số vé đã bán rồi chèn. Dưới SI bị bán vượt (phantom)
SELECT COUNT(*) FROM ticket_sale WHERE type = :t;      -- >= quota -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);

-- ww (counter): trừ số vé còn lại có điều kiện. Đúng ở mọi cấu hình
UPDATE inventory SET remaining = remaining - 1 WHERE type = :t AND remaining > 0;  -- 0 dòng -> "hết vé"
INSERT INTO ticket_sale VALUES (:req, :t, :price, :w);
```

- **rw:** hai người mua cùng đếm được 59 rồi cùng chèn **hai dòng khác nhau**. Hai transaction không ghi chung dòng nào, nên luật first-updater-wins của SI không bao giờ kích hoạt. Xung đột nằm trên vị từ "vé hạng X" (giống ví dụ ở mục 2.1.2).
- **ww:** đây là cách "vật chất hóa xung đột" (materialize the conflict, Cahill 2009 §2.8.5): xung đột trên vị từ được biến thành xung đột ghi-ghi trên một dòng có thật.
  - Không thể dùng cách "nâng cấp" (promotion, tức là ghi lại chính dòng đã đọc), vì dòng gây phantom chưa tồn tại lúc đọc.
  - ww cũng là cách các hệ thống bán vé thật hay dùng: một bộ đếm tồn kho cho mỗi hạng.

### Hai loại transaction theo chi phí làm lại (`--cost`)

Phần chuẩn bị nằm **trước** lúc lấy khóa, nên thời gian giữ khóa không đổi; chỉ phần việc mất đi khi bị hủy là lớn lên.

| Loại transaction | Nội dung | Ý nghĩa |
|---|---|---|
| cheap | chỉ 2 câu lệnh như trên | Transaction mua vé rất ngắn. |
| expensive | thêm 20 câu `SELECT value FROM price_rule WHERE id = ?` để tính giá, **trước** bước kiểm tra số vé | Bị hủy thì mất 20 câu đó, phải làm lại. Thời gian giữ khóa vẫn như cheap. |

Không đo MySQL `REPEATABLE READ`. Đó không phải SI: `UPDATE`/`INSERT` đọc phiên bản mới nhất, nên không so được trực tiếp với SI của PostgreSQL.

### Số đo

| Cột trong `ket_qua/summary.csv` | Ý nghĩa |
|---|---|
| `tickets_per_s_sale` | Throughput: số vé bán được chia cho `sale_phase_s` (thời điểm vé cuối cùng được bán). **Phải đọc cùng số vé không bán được**: nếu người mua bỏ cuộc thì giai đoạn bán kết thúc sớm, và throughput trông có vẻ cao. |
| `oversell_*` | Số vé bán vượt quota, đếm trong DB sau lượt chạy. |
| `bought` / `soldout` / `failed` | Số yêu cầu theo từng kết quả. |
| `sellout_<hạng>_s` | Thời điểm vé cuối cùng của hạng đó được bán. |
| `abort_rate_pct`, `abort_causes` | Số lần thử bị hủy chia cho tổng số lần thử; nguyên nhân theo SQLSTATE hoặc mã lỗi. |
| `wasted_ms` | Tổng thời gian của các lần thử bị hủy, tức phần việc bị vứt đi. |
| `lock_wait_ms` | Tổng thời gian chờ khóa. MySQL: delta của `Innodb_row_lock_time`. PostgreSQL: lấy mẫu `pg_stat_activity` mỗi 10 ms. |
| `p95_buy_ms` | p95 latency của các yêu cầu mua được, gồm cả các lần thử lại. Yêu cầu thất bại không tính. |

"Vé không bán được" không có cột riêng: lấy 36.000 trừ `bought`, hoặc xem `per_type.remaining` trong `runs.jsonl`.

## Những điều phát hiện khi chạy thử

1. **Seq Scan trên bảng nhỏ làm SSI hủy oan.**
   - `inventory` chỉ có 4 dòng, nên planner chọn Seq Scan cho `UPDATE … WHERE type = X`.
   - Seq Scan lấy SIReadLock trên **cả bảng**, nên mua hạng Vàng "xung đột" với mua hạng Bạc.
   - Lần chạy thử ww có hàng chục nghìn abort `rw_dependencies`, dù không ai đọc `ticket_sale`.
   - InnoDB luôn tra theo PRIMARY KEY. Để công bằng, `ticket.py` đặt `enable_seqscan = off` cho phiên PostgreSQL, giống `02_2_2_dbt2++`. Sau khi sửa, SSI có thêm nhiều nhất vài trăm abort `rw_dependencies` mỗi điểm đo ww (so với hàng trăm nghìn abort `concurrent update`).
2. **`deadlock_timeout = 1 s` của PostgreSQL.** Dùng `20ms`, vì InnoDB phát hiện deadlock ngay lập tức.
3. **SSI nâng khóa lên cấp cao hơn ở rw.**
   - `COUNT(*)` của một hạng quét hàng nghìn index entry. PostgreSQL nâng SIReadLock lên cấp trang rồi cấp bảng, theo `max_pred_locks_per_relation = -2`, tức 32 trang.
   - Thử nới giới hạn này lên 100.000 (chỉ để chẩn đoán): abort ở 4 worker giảm từ 59 % xuống 40 %, số yêu cầu thất bại giảm từ 822 xuống 181. Vậy khoảng một phần ba số abort là do nâng cấp khóa, phần còn lại là xung đột thật.
   - Bộ đo chính thức dùng ngưỡng nâng khóa mặc định.
4. **SSI hết bộ nhớ chia sẻ cho predicate lock.**
   - Với expensive, mỗi transaction giữ khoảng 20 SIReadLock trên `price_rule`. Khóa của transaction đã commit được giữ cho tới khi mọi transaction chạy chồng lên nó kết thúc.
   - Sức chứa mặc định là `max_pred_locks_per_transaction (64) × max_connections (100)` = 6.400 khóa, cộng phần dư của bảng băm.
   - Khi đầy, transaction nhận lỗi `53200 out of shared memory`. Lỗi này không phải 40001, nên ứng dụng không thử lại mà tính là **thất bại**.
   - Lưới mặc định gặp lỗi này ở: ww expensive 4 worker (567–771 lần mỗi lượt) và rw cheap 4 worker (30–139 lần mỗi lượt).
   - Hai điểm đó được **chạy lại** với `max_pred_locks_per_transaction = 512` và `max_pred_locks_per_relation = 32` (giữ ngưỡng nâng khóa như cũ; thông số này cần khởi động lại server). Lưới rw expensive chạy toàn bộ với 512/32 ngay từ đầu. Xem mục 4 của phần kết quả.
   - Đây là chi phí tài nguyên có thật của SSI. InnoDB cũng giữ khóa shared, nhưng nhả ngay khi commit.

## Kết quả

**Điều kiện chạy:**
- PostgreSQL 18.7 và MySQL 26.10.0, đều trên tmpfs, buffer 128 MB, fsync bật.
- Mọi điểm đo lặp 5 lần, lấy trung vị. Seed 42–46: cùng seed thì PostgreSQL và MySQL nhận cùng một chuỗi yêu cầu.
- Số liệu: `../ket_qua/summary.csv`; các điểm SSI chạy lại với predicate lock 512/32: `../ket_qua/summary_predlock512.csv`. Hình: `../figures/`.

### 1. rw, cheap: tính đúng đắn

| Worker | SI bán vượt | SSI bán vượt | 2PL bán vượt |
|---|---|---|---|
| 1 | 0 | 0 | 0 |
| 4 | **2** | 0 | 0 |
| 16 | **16** | 0 | 0 |
| 32 | **39** | 0 | 0 |
| 64 | **73** | 0 | 0 |

Throughput (vé/s) và số vé không bán được:

| Worker | SI | SSI | 2PL | SSI / 2PL | Abort SSI | Abort 2PL | Vé không bán được SSI / 2PL |
|---|---|---|---|---|---|---|---|
| 1 | 1.062 | 814 | 226 | 3,6× | 0 | 0 | 0 / 0 |
| 4 | 2.842 | 830 † | 440 | 1,9× | 40,5 % | 6,7 % | 0 / 0 |
| 16 | 6.015 | 597 | 229 | 2,6× | 75,4 % | 58,0 % | 3.182 / 0 |
| 32 | 6.237 | 507 | 98 | 5,2× | 78,2 % | 91,5 % | 4.146 / 4.034 |
| 64 | 5.100 | 514 | 67 | **7,7×** | 77,8 % | **89,1 %** | 4.027 / 3.696 |

† Số chạy lại với predicate lock 512/32 (lưới mặc định: 821 vé/s, có lỗi `53200`), xem mục 4.

**Nhận xét:**
- **SI nhanh nhất nhưng sai.** Đây đúng là câu chuyện của ban tổ chức.
- **SSI đúng, và nhanh hơn 2PL 1,9–7,7 lần.** Nguyên nhân bên phía 2PL:
  - Ngay ở 1 worker, 2PL đã chậm hơn 3,6 lần. Dưới SERIALIZABLE, `COUNT(*)` là một locking read: nó lấy khóa shared trên từng index entry của hạng, tức tới 20.000 khóa mỗi transaction với hạng Đồng.
  - Khi có tranh chấp, hai người cùng đếm thì cùng giữ khóa shared trên khoảng index, kể cả gap lock `S,GAP` ở cuối khoảng. Sau đó `INSERT` của mỗi người cần insert-intention lock vào đúng khoảng trống đó, bị gap lock của người kia chặn, và thành deadlock. Đã kiểm chứng bằng `performance_schema.data_locks` (SSI05, Section B).
  - Ở 64 worker có 2,3 triệu deadlock và 41.274 yêu cầu thất bại mỗi lượt (trung vị). Throughput của 2PL ở 32–64 worker dao động rất mạnh giữa các lần lặp (43–193 vé/s).
- **Ở rw, 2PL vừa chờ vừa hủy.** Cách "chờ" không đem lại lợi ích gì, nên **giả thuyết sai** ở đây.
- **Cả hai cách đúng đều để lại vé không bán được.** Lý do: người mua bỏ cuộc sau 10 lần bị hủy, trong khi hạng Đồng chỉ có khoảng 25.000 người muốn mua cho 20.000 vé.

### 2. ww: chờ so với hủy rồi làm lại

Throughput (vé/s):

| Worker | cheap SI | cheap SSI | cheap 2PL | cheap 2PL / SSI | expensive SI | expensive SSI | expensive 2PL | expensive 2PL / SSI |
|---|---|---|---|---|---|---|---|---|
| 1 | 6.027 | 6.093 | 3.808 | 0,63 | 1.017 | 980 | 493 | 0,50 |
| 4 | 10.332 | 10.028 | 6.034 | 0,60 | 1.335 | 1.224 † | 850 | 0,69 |
| 16 | 6.335 | 5.080 | 6.093 | **1,20** | 831 | 777 | 1.488 | **1,92** |
| 32 | 3.458 | 3.508 | 6.188 | **1,76** | 531 | 479 | 1.363 | **2,85** |
| 64 | 2.358 | 2.298 | 5.915 | **2,57** | 326 | 230 | 1.333 | **5,78** |

† Số chạy lại với predicate lock 512/32 (lưới mặc định: 1.201 vé/s, có lỗi `53200`), xem mục 4.

Abort, phần việc bị vứt đi và vé không bán được, ở 64 worker:

| | cheap SSI | cheap 2PL | expensive SSI | expensive 2PL |
|---|---|---|---|---|
| Abort | 75,2 % (gần như toàn bộ `concurrent update`) | 0 | 78,9 % | 0 |
| Yêu cầu thất bại | 13.025 | 0 | 21.609 | 0 |
| Vé không bán được | 3.259 | 0 | 6.435 | 0 |
| `wasted_ms` (việc bị vứt đi) | 782.522 | 0 | 7.156.125 | 0 |
| `lock_wait_ms` | 249.990 | 417.233 | 5.640 | 1.310.425 |
| p95 latency (ms) | 31,6 | 20,5 | 183,7 | 72,8 |

**Nhận xét:**
- **Ở 1–4 worker PostgreSQL thắng** (2PL chỉ bằng 0,50–0,69 throughput của SSI). Khi ít tranh chấp, chỉ còn khác biệt về tốc độ engine và driver, giống SIBENCH và DBT2++.
- **Từ 16 worker trở lên 2PL thắng** (5/6 trường hợp; riêng cheap 16 worker SI vẫn nhỉnh hơn), và khoảng cách tăng theo số worker lẫn theo chi phí làm lại.
  - 2PL gần như không giảm tốc khi thêm worker (6.034–6.188 vé/s ở cheap, 4–64 worker). Bộ đếm tồn kho của mỗi hạng là một dòng, nên các transaction đơn giản là xếp hàng.
  - PostgreSQL giảm mạnh. Khi người giữ dòng tồn kho commit, **cả đoàn** người đang chờ dòng đó đều nhận 40001, cùng làm lại, rồi lại chỉ có một người thắng.
- **Chia cho hệ số engine ở 1 worker** (0,63 với cheap, 0,50 với expensive), riêng phần cơ chế ở 64 worker làm 2PL nhanh hơn khoảng **4 lần** khi cheap và **12 lần** khi expensive.
- **Hủy rồi làm lại tốn hơn chờ, và càng tốn khi transaction càng dài.**
  - expensive 64 worker: SSI vứt đi 7.156 s công việc. 2PL chỉ chờ tổng cộng 1.310 s, và không vứt đi gì.
  - Đây chính là điều kiện giả thuyết nêu ra.
- **SI ≈ SSI.** Gần như mọi abort là `concurrent update`, và loại abort này SI cũng gặp. Ở ww, SSI không tốn thêm gì đáng kể so với SI. Thứ làm PostgreSQL thua là luật first-updater-wins ở mọi mức cô lập dùng snapshot. PostgreSQL `READ COMMITTED` sẽ chờ rồi kiểm tra lại dòng mới nhất (EvalPlanQual) giống InnoDB, và vẫn đúng với ww, nhưng không được đo ở đây.
- **PostgreSQL để lại vé không bán được** (3.259 vé ở cheap, 6.435 ở expensive) vì người mua bỏ cuộc sau 10 lần thử. Với ban tổ chức, đây là doanh thu mất, không chỉ là chậm.

### 3. rw, expensive: SSI hủy vì xung đột đọc-ghi và làm lại đắt

Đây là phép đo gần nhất với giả thuyết "SSI hủy vì rw + làm lại đắt". Ở rw, abort của SSI **100 % là `rw_dependencies`** (không có `concurrent update`, vì không ai sửa chung một dòng). Mỗi lần làm lại phải chạy lại 20 truy vấn chuẩn bị. Lưới này chạy với predicate lock 512/32 (mục 4), không lần nào gặp lỗi `53200`. Năm lần lặp rất sát nhau (ví dụ SSI 16 worker: 330–354 vé/s).

| Worker | SI vé/s (bán vượt) | SSI vé/s | 2PL vé/s | SSI / 2PL expensive | SSI / 2PL cheap (mục 1) |
|---|---|---|---|---|---|
| 1 | 571 (0) | 497 | 177 | 2,8× | 3,6× |
| 4 | 1.296 (**2**) | 574 | 361 | 1,6× | 1,9× |
| 16 | 2.695 (**13**) | 334 | 299 | **1,12×** | 2,6× |
| 32 | 2.390 (**34**) | 236 | 81 | 2,9× | 5,2× |
| 64 | 1.723 (**71**) | 224 | 48 | 4,7× | 7,7× |

| Worker | Abort SSI / 2PL | Yêu cầu thất bại SSI / 2PL | Vé không bán được SSI / 2PL | Việc bị vứt đi SSI / 2PL (s) | Chờ khóa 2PL (s) |
|---|---|---|---|---|---|
| 4 | 29,9 % / 1,6 % | 695 / 0 | 0 / 0 | 126 / 13 | 12 |
| 16 | 70,0 % / 22,6 % | 10.520 / 295 | 2.402 / 0 | 1.238 / 751 | 300 |
| 32 | 77,0 % / 78,9 % | 16.299 / 24.614 | 4.524 / 4.322 | 3.561 / 10.903 | 3.937 |
| 64 | 77,9 % / 82,4 % | 16.398 / 28.905 | 4.486 / 3.774 | 7.452 / 40.758 | 19.449 |

Abort của 2PL gần như toàn bộ là deadlock (1213); ở 64 worker có 1,68 triệu deadlock và lượt chạy dài khoảng 660 s.

**Nhận xét:**
- **Làm lại đắt có làm SSI thiệt hơn.** Khoảng cách với 2PL thu hẹp ở 1–16 worker (ở 16 worker chỉ còn 1,12 lần, sát nhất trong mọi phép đo rw). SSI đạt đỉnh ở 4 worker rồi giảm dần, CPU 95–98 % chủ yếu để làm lại việc bị hủy. Ở 16 worker SSI để lại 2.402 vé không bán được, 2PL bán hết.
- **Nhưng 2PL vẫn không thắng ở điểm nào.** Hai người cùng đếm tạo chu trình rw giữa hai transaction; dưới 2PL chu trình này luôn thành deadlock, nên 2PL cũng phải hủy rồi làm lại, cũng phải trả "làm lại đắt". Từ 32 worker trở lên deadlock bùng nổ: 2PL vứt đi 40.758 s công việc ở 64 worker, gấp 5,5 lần SSI, và khoảng cách lại nới ra (4,7 lần).
- **Kết luận cho giả thuyết:** khi SSI hủy vì rw trong chu trình hai transaction, 2PL không "chỉ chờ" được, nên giả thuyết không đứng được ở kịch bản này. Muốn thấy 2PL thắng nhờ chờ trong khi SSI hủy vì rw, cần cấu trúc không có chu trình chờ, như SIBENCH N = 10 với 16 worker.

### 4. Chạy lại SSI với bảng predicate lock lớn hơn

Cấu hình: `max_pred_locks_per_transaction = 512`, `max_pred_locks_per_relation = 32` (giữ ngưỡng nâng khóa như mặc định), lặp 5 lần, lấy trung vị. Không lần chạy nào gặp lỗi `53200` hay bán vượt. Sau khi chạy xong, server đã được trả về giá trị mặc định (64/−2). Lưới rw expensive (mục 3) chạy toàn bộ với 512/32 ngay từ đầu nên không nằm trong bảng này.

| Điểm đo | Lưới mặc định: vé/s · thất bại (lỗi `53200` mỗi lượt) | Chạy lại: vé/s · thất bại · abort | 2PL / SSI sau khi chạy lại |
|---|---|---|---|
| rw cheap, 4 worker | 821 · 1.860 (30–139) | 830 · 1.598 · 40,5 % | 0,53 |
| ww expensive, 4 worker | 1.201 · 1.182 (567–771) | 1.224 · 555 · 23,3 % | 0,69 |

rw ở lần chạy lại dao động mạnh (363–990 vé/s); trung vị vẫn gần bằng lưới mặc định.

**Nhận xét:**
- Nới bảng lock chỉ làm hết lỗi `53200`. Throughput gần như không đổi hoặc tăng nhẹ, nên các kết luận ở mục 1 và 2 giữ nguyên.
- Với transaction có nhiều lượt đọc và tải đồng thời cao, SSI phải chọn một trong hai cái giá:
  - Hoặc cấp bộ nhớ cho predicate lock lớn hơn mặc định.
  - Hoặc chịu lỗi `53200`. Lỗi này ứng dụng thường không thử lại, nên tính là thất bại.

  Đây là chi phí riêng của SSI. SI không gặp cả hai.

## Kết luận cho câu hỏi "2PL thắng khi nào?"

Giả thuyết **đúng có điều kiện**. MySQL SERIALIZABLE (2PL) nhanh hơn PostgreSQL (cả SI lẫn SSI) khi hội đủ ba điều:
1. Xung đột là **ghi-ghi trên một dòng nóng** (ww). Khi đó InnoDB chỉ chờ, không bao giờ hủy.
2. **Nhiều người giành cùng lúc**: từ khoảng 16 worker trở lên cho 4 dòng nóng.
3. **Làm lại tốn hơn chờ**: lợi thế tăng từ 1,2–2,6 lần (cheap) lên 1,9–5,8 lần (expensive), dù thời gian giữ khóa không đổi.

Ngoài ba điều đó thì PostgreSQL thắng:
- **Ít tranh chấp (1–4 worker):** PostgreSQL nhanh hơn 1,4–2 lần. Đây là tốc độ engine, giống SIBENCH và DBT2++.
- **Xung đột trên vị từ (rw):** khóa shared và gap lock trên khoảng index của InnoDB dẫn tới deadlock. 2PL vừa chờ vừa hủy, và SSI nhanh hơn 1,9–7,7 lần (cheap) hoặc 1,1–4,7 lần (expensive, mục 3). Làm lại đắt thu hẹp khoảng cách nhưng không đảo chiều.

Về tính đúng đắn: chỉ có SI sai, và chỉ ở rw. Nếu ban tổ chức viết theo ww, SI đã đủ đúng, và SSI không tốn thêm gì đáng kể. Nếu viết theo rw, SSI sửa được lỗi bán vượt với giá chậm hơn SI tới khoảng 12 lần (8–12 lần từ 16 worker trở lên), nhưng vẫn nhanh hơn 2PL.

**Giới hạn của phép đo:**
- `--max-retries 10` quyết định số vé không bán được của PostgreSQL. Nếu cho thử lại vô hạn, PostgreSQL sẽ bán hết vé nhưng chậm hơn nữa.
- Không đo PostgreSQL `READ COMMITTED` và `SELECT … FOR UPDATE` trên dòng tồn kho. Hai cách này chờ giống InnoDB.

## File thủ công từng bước

| File | Nội dung |
|---|---|
| [SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql](SSI05_Ticket_Oversell_PostgreSQL_pgAdmin.sql) | **A.** SI rw: bán 61 vé cho 60 chỗ. **B.** SSI: `INSERT` của B bị lỗi 40001 *rw-dependencies* ngay lập tức; B thử lại thì thấy hết vé (60). **C.** Cái bẫy: SI + `FOR UPDATE` trên `ticket_type`. B có chờ, nhưng snapshot đã chụp từ trước khi chờ, nên vẫn bán 61 vé. **D.** SI ww: B chờ rồi nhận 40001 *concurrent update*, phải làm lại cả phần chuẩn bị; kết quả 60. |
| [SSI05_Ticket_Oversell_MySQL_Workbench.sql](SSI05_Ticket_Oversell_MySQL_Workbench.sql) | **A.** A chèn trước khi B đếm: B chờ rồi thấy 60, không ai bị hủy. **B.** Hai người cùng đếm trước: deadlock 1213, nạn nhân thử lại thì thấy hết vé (60). **C.** ww: B chờ rồi thấy `remaining = 0`, không lỗi, không phải làm lại gì. |

Cả hai file đã được chạy lại từng bước trên PostgreSQL 18.7 và MySQL 26.10.0, mọi EXPECT đều khớp.

## Chạy

Cần hai instance tmpfs, khởi động bằng `../../02_2_1_sibench/script/tmpfs_db.sh start all`. Thư viện Python: `pip install -r ../../02_1_ssi_anomaly/script/requirements.txt`.

```bash
python ticket.py load --engine pg
```

```bash
MYSQL_PWD=... python ticket.py load --engine my
```

```bash
python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000
```

```bash
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap --users 100000
```

```bash
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost expensive --users 100000
```

Lưới rw expensive và hai điểm chạy lại ở mục 4 cần đặt trước trên server PostgreSQL `max_pred_locks_per_transaction = 512`, `max_pred_locks_per_relation = 32` rồi khởi động lại. Mỗi lệnh `run` mặc định lặp 3 lần (seed 42–44); hai lần còn lại chạy thêm với `--seed 45 --reps 2 --out results_extra`.

Một số tham số khác:
- `--prep-queries 20`: số truy vấn tra cứu ở expensive.
- `--max-retries 10`.
- `--max-run-s 1800`: thời gian chạy tối đa mỗi cấu hình.
- `--pg-deadlock-timeout 20ms`.
- `--pg-allow-seqscan`: bật lại Seq Scan, để tái hiện lỗi hủy oan ở mục "phát hiện" số 1.

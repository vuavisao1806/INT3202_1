# 2.2.3 Case study hệ thống bán vé

Nhóm tự thiết kế: bán 36.000 vé (4 hạng: 1.000 / 5.000 / 10.000 / 20.000) cho 100.000 yêu cầu mua, mỗi
yêu cầu chọn đều một hạng.

## Thuật ngữ

Cùng thuật ngữ với báo cáo:

| Trong báo cáo | Tên cấu hình trong script | Ý nghĩa |
|---|---|---|
| SI | `pg-si` | Cơ chế Snapshot isolation, tức mức cô lập `REPEATABLE READ` của PostgreSQL |
| SSI | `pg-ssi` | Cơ chế Serializable snapshot isolation, tức mức cô lập `SERIALIZABLE` của PostgreSQL |
| 2PL | `my-ser` | Cơ chế Lock-based, tức mức cô lập `SERIALIZABLE` của MySQL với `autocommit=0` (mọi `SELECT` trong transaction để lại khóa shared) |

- **Worker:** số transaction có thể xử lý đồng thời: 1, 4, 16, 32, 64.
- **rw / ww:** hai phiên bản kiểm tra số vé còn lại, gọi theo loại xung đột:
  - **rw** (`--mode count-insert`): đếm số vé đã bán trong `ticket_sale` rồi chèn một vé. Hai transaction
    không ghi chung dòng nào, xung đột là đọc-ghi trên vị từ, nên dưới SI có thể bán vượt.
  - **ww** (`--mode counter`): trừ số vé còn lại trong `inventory` rồi chèn một vé. Mọi người cùng sửa một
    dòng nóng, xung đột là ghi-ghi.
- **cheap / expensive:** loại transaction. expensive thêm 20 truy vấn lấy chi phí phát sinh từ `price_rule`
  trước khi mua, nên bị hủy thì mất nhiều công hơn khi làm lại.
- **Throughput (vé/s):** số vé bán được mỗi giây trong giai đoạn bán; mỗi vé là một transaction mua commit
  thành công.
- **p95 latency (ms)** và **số lần abort/retry** trong bảng của báo cáo là của SSI.

Mỗi cấu hình chạy tối đa 30 phút trên tmpfs, mỗi yêu cầu thất bại nếu sau 10 lần thử lại vẫn bị hủy. Mỗi
điểm đo lặp 5 lần, lấy trung vị.

```
script/
  ticket.py        nạp dữ liệu và chạy benchmark (load / run)
  SSI05_*.sql      kịch bản bán vượt để chạy tay trên pgAdmin / MySQL Workbench
  README.md        thiết kế, các phát hiện khi chạy thử và phân tích chi tiết
ket_qua/           kết quả 5 lần lặp (seed 42-46) dùng trong báo cáo
  summary.csv                 trung vị qua 5 lần lặp, mỗi dòng một tổ hợp (cấu hình, rw/ww, loại transaction, worker)
  spread.csv                  chỉ số chính của từng lần lặp, trung vị 3 lần đầu so với 5 lần
  runs.jsonl                  số đo đầy đủ của từng lần chạy
  *_predlock512.*             các điểm SSI chạy lại với predicate lock 512/32, cùng định dạng
figures/   trung vị 5 lần lặp
  ticket_throughput_{ww,rw}_{cheap,expensive}_100k.pdf
  ticket_p95_latency_{ww,rw}_{cheap,expensive}_100k.pdf
```

## Chạy

Cần instance tmpfs dựng bằng `02_2_1_sibench/script/tmpfs_db.sh start all`.

```bash
cd script
python ticket.py load --engine pg
MYSQL_PWD=... python ticket.py load --engine my
python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap,expensive --users 100000
python ticket.py --seed 45 run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000 --reps 2 --out results_extra
```

## Kết quả

- **rw:** SI có throughput cao nhất nhưng bán vượt vé ở mọi điểm có hơn 1 worker: 2 / 16 / 39 / 73 vé
  (cheap) và 2 / 13 / 34 / 71 vé (expensive) ở 4 / 16 / 32 / 64 worker. SSI không bán vượt. Số lần
  abort/retry của SSI tăng theo số worker, nhưng SSI vẫn nhanh hơn 2PL ở mọi điểm, 1,9-7,7 lần với cheap
  và 1,1-4,7 lần với expensive. 2PL bị deadlock: `COUNT(*)` để lại khóa shared trên index của hạng vé, rồi
  lệnh `INSERT` của hai bên chờ nhau, nên một bên phải hủy và làm lại.
- **ww:** chuyển xung đột đọc-ghi thành ghi-ghi trên một dòng của `inventory`. SI đã đảm bảo được
  serializable (hai bên cùng sửa một dòng thì một bên bị hủy), còn 2PL hết deadlock vì hai bên chỉ có thể
  chờ nhau theo một chiều. Throughput của mỗi cấu hình ở ww cao hơn ở rw (không xét SI ở rw).
- Ở ww với 16 / 32 / 64 worker, SI và SSI bị abort/retry quá nhiều nên mất lợi thế của việc chạy ngay rồi
  hủy. Chi phí làm lại lớn làm điều này rõ hơn: throughput expensive thấp hơn cheap khoảng 6-10 lần. 2PL
  chờ khóa nên có throughput cao nhất ở 5/6 điểm này.
- **p95 latency:** ở rw, SI luôn thấp nhất nhưng sai. SSI cao hơn 2PL ở 4 điểm: cheap 32 worker và
  expensive 4 / 32 / 64 worker. Ở ww, 2PL có xu hướng thấp nhất, rồi tới SI, cuối cùng là SSI, vì SI đã
  đủ nên SSI chỉ thêm overhead.
- Kết luận: chạy ngay rồi hủy không phải lúc nào cũng tốt, nhất là khi số lần abort/retry lớn và chi phí làm
  lại cao. Cùng một mục đích nhưng thiết kế CSDL và truy vấn khác nhau có thể cho hiệu năng khác hẳn.

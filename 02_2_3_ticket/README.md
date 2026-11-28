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

- **Tính đúng đắn (rw):** SI bán vượt 2 / 16 / 39 / 73 vé (cheap) và 2 / 13 / 34 / 71 vé (expensive) ở
  4 / 16 / 32 / 64 worker. SSI và 2PL không lần nào bán vượt; SSI phải trả bằng 30-78% số lần thử bị hủy.
- **rw:** SSI nhanh hơn 2PL ở mọi điểm đo, 1,9-7,7 lần với cheap và 1,1-4,7 lần với expensive. 2PL vừa chờ
  vừa bị deadlock: khóa shared của `COUNT(*)` (kể cả gap lock) chặn lệnh `INSERT` của bên kia, tới 92% số
  lần thử bị hủy.
- **ww:** SI và SSI gần như trùng nhau, vì cả hai đều hủy transaction đến sau khi hai bên cùng sửa một
  dòng (first-updater-wins). Ở 1-4 worker PostgreSQL nhanh hơn 1,4-2 lần. Từ 16 worker trở lên 2PL nhanh
  hơn SSI 1,2-2,6 lần (cheap) và 1,9-5,8 lần (expensive), không có yêu cầu nào thất bại, còn PostgreSQL bị
  hủy 60-79% số lần thử. 2PL cho các transaction xếp hàng chờ khóa rồi chạy tiếp, còn PostgreSQL bắt
  transaction đến sau làm lại từ đầu, nên chi phí làm lại càng lớn thì 2PL càng có lợi.

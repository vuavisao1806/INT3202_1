# 2.2.3 Case study hệ thống bán vé

Nhóm tự thiết kế: bán 36.000 vé (4 hạng) cho 100.000 hoặc 1.000.000 yêu cầu mua, 1-64 worker, ở 3 cấu
hình `pg-si`, `pg-ssi`, `my-ser`. Có hai kiểu viết transaction mua vé:

- `counter`: đọc số vé còn lại trong bảng `inventory` rồi trừ đi 1. Mọi người cùng sửa một dòng nóng.
- `count-insert`: đếm số vé đã bán rồi thêm một dòng vé mới. Hai transaction không ghi cùng dòng nên dưới
  SI có thể bán vượt.

Chi phí của transaction có 3 mức: `cheap` (2 câu lệnh), `expensive` (thêm 20 câu đọc bảng giá trước khi
trừ vé, nên bị hủy thì mất nhiều công hơn) và `pay-inside` (ngủ 10 ms trước `COMMIT`, giả lập gọi cổng
thanh toán trong lúc giữ khóa).

```
script/
  ticket.py        nạp dữ liệu và chạy benchmark (load / run)
  SSI05_*.sql      kịch bản bán vượt để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/           results/, results_predlock512/ và các log results_*.log của từng nhóm đo
```

## Chạy

Cần instance tmpfs dựng bằng `02_2_1_sibench/script/tmpfs_db.sh start all`.

```bash
cd script
python ticket.py load --engine pg
MYSQL_PWD=... python ticket.py load --engine my
python ticket.py run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap --users 100000
```

## Kết quả

- SI bán vượt với kiểu `count-insert`: thừa 2 / 12 / 41 / 74 vé ở 4 / 16 / 32 / 64 worker. SSI và MySQL
  SERIALIZABLE không lần nào bán vượt. SSI phải trả bằng 40-79% lần thử bị hủy.
- Với kiểu `counter`, từ 16 worker trở lên MySQL nhanh hơn PostgreSQL 1,0-2,6 lần (`cheap`) và 1,9-5,3
  lần (`expensive`), không yêu cầu nào thất bại. Với 100.000 yêu cầu, PostgreSQL bị hủy 60-77% lần thử. MySQL cho các
  transaction xếp hàng chờ khóa rồi chạy tiếp, còn PostgreSQL bắt transaction đến sau làm lại từ đầu, nên
  chi phí làm lại càng lớn thì MySQL càng có lợi.
- `pg-si` và `pg-ssi` gần như trùng nhau ở kiểu `counter`, vì cả hai đều hủy transaction khi hai bên cùng
  sửa một dòng. Lợi thế của MySQL ở đây đến từ cách xử lý xung đột ghi-ghi.
- MySQL thua khi ít worker (1-4, PostgreSQL nhanh hơn 1,5-2 lần) và ở kiểu `count-insert` (SSI nhanh hơn
  2-6 lần), vì MySQL vừa phải chờ vừa bị deadlock, tới 89% lần thử bị hủy ở 64 worker.

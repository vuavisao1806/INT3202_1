# 2.2.3 Case study hệ thống bán vé

Nhóm tự thiết kế: bán 36.000 vé (4 hạng) cho 100.000 hoặc 1.000.000 yêu cầu mua, 1-64 worker, ở 3 cấu
hình `pg-si`, `pg-ssi`, `my-ser`. Có hai kiểu viết transaction mua vé, gọi theo loại xung đột:

- **ww** (`counter`): trừ số vé còn lại trong bảng `inventory` rồi thêm một dòng vé. Mọi người cùng sửa
  một dòng nóng, nên xung đột là ghi-ghi.
- **rw** (`count-insert`): đếm số vé đã bán rồi thêm một dòng vé mới. Hai transaction không ghi cùng dòng,
  xung đột là đọc-ghi trên vị từ, nên dưới SI có thể bán vượt.

Chi phí của transaction có 3 mức: `cheap` (2 câu lệnh), `expensive` (thêm 20 câu đọc bảng giá trước khi
mua, nên bị hủy thì mất nhiều công hơn) và `pay-inside` (ngủ 10 ms trước `COMMIT`; chỉ đo phụ, không đưa
vào báo cáo). Mỗi điểm đo lặp 5 lần, lấy trung vị.

```
script/
  ticket.py        nạp dữ liệu và chạy benchmark (load / run)
  SSI05_*.sql      kịch bản bán vượt để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/           kết quả 5 lần lặp (seed 42-46) dùng trong báo cáo
  summary.csv                 trung vị qua 5 lần lặp, mỗi dòng một tổ hợp (cấu hình, kiểu, chi phí, users, worker)
  spread.csv                  chỉ số chính của từng lần lặp, trung vị 3 lần đầu so với 5 lần
  runs.jsonl                  số đo đầy đủ của từng lần chạy
  *_predlock512.*             các điểm pg-ssi chạy lại với predicate lock 512/32, cùng định dạng
figures/   chỉ 100.000 yêu cầu, trung vị 5 lần lặp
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
python ticket.py run pg-si pg-ssi my-ser --mode count-insert --cost cheap --users 100000
python ticket.py --seed 45 run pg-si pg-ssi my-ser --mode counter --cost cheap,expensive --users 100000 --reps 2 --out results_extra
```

## Kết quả

- SI bán vượt với kiểu rw: thừa 2 / 16 / 39 / 73 vé ở 4 / 16 / 32 / 64 worker. SSI và MySQL SERIALIZABLE
  không lần nào bán vượt. SSI phải trả bằng 30-79% lần thử bị hủy.
- Với kiểu ww, từ 16 worker trở lên MySQL nhanh hơn PostgreSQL 1,2-2,6 lần (`cheap`) và 1,9-5,8 lần
  (`expensive`) ở 100.000 yêu cầu; ở 1.000.000 yêu cầu là 1,5-2,7 và 2,0-8,0 lần. MySQL không có yêu cầu
  nào thất bại, còn PostgreSQL bị hủy 60-79% lần thử. MySQL cho các transaction xếp hàng chờ khóa rồi chạy
  tiếp, còn PostgreSQL bắt transaction đến sau làm lại từ đầu, nên chi phí làm lại càng lớn thì MySQL càng
  có lợi.
- `pg-si` và `pg-ssi` gần như trùng nhau ở kiểu ww, vì cả hai đều hủy transaction khi hai bên cùng sửa một
  dòng. Lợi thế của MySQL ở đây đến từ cách xử lý xung đột ghi-ghi.
- MySQL thua khi ít worker (1-4, PostgreSQL nhanh hơn 1,4-2 lần) và ở kiểu rw (SSI nhanh hơn 1,9-7,7 lần
  với `cheap`, 1,1-4,7 lần với `expensive`), vì MySQL vừa phải chờ vừa bị deadlock: khóa chia sẻ của
  `COUNT(*)` chặn lệnh `INSERT` của bên kia, tới 89% lần thử bị hủy ở 64 worker.

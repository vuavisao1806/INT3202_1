# SmallBank

Báo cáo chưa có mục riêng cho thử nghiệm này. SmallBank theo Cahill (2009) có 100.000 khách hàng và 5
loại transaction ngắn (Balance, DepositChecking, TransactSavings, Amalgamate, WriteCheck), mỗi loại
chiếm 20%. Cấu trúc Balance, WriteCheck, TransactSavings có thể gây bất thường dưới SI. Mức tranh chấp
chỉnh bằng hotspot: 90% lượt chọn rơi vào H khách "nóng", với H = 10, 100, 1.000, 10.000 hoặc `all`. Có 5
cấu hình `pg-si`, `pg-ssi`, `pg-ssi-noro`, `my-rr`, `my-ser`.

```
script/
  smallbank.py     nạp dữ liệu và chạy benchmark (load / run)
  SSI04_*.sql      kịch bản WriteCheck để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/           results/, results_recheck/, results_pg.log, results_my.log
```

## Chạy

Cần instance tmpfs dựng bằng `02_2_1_sibench/script/tmpfs_db.sh start all`.

```bash
cd script
python smallbank.py load --engine pg
python smallbank.py load --engine my
python smallbank.py run pg-si pg-ssi pg-ssi-noro > results_pg.log 2>&1
MYSQL_PWD=... python smallbank.py run my-rr my-ser > results_my.log 2>&1
```

## Kết quả

- SSI so với SI là 0,95-1,24 lần, MySQL SERIALIZABLE so với REPEATABLE READ là 0,96-1,03 lần, nên chọn
  mức cô lập nào cũng không ảnh hưởng nhiều tới thông lượng.
- Khi chỉ có 10 khách nóng, PostgreSQL bị hủy khoảng 14% lần thử ở cả SI và SSI, chủ yếu do hai bên cùng
  sửa một dòng. MySQL gần như không phải hủy (0,05%).

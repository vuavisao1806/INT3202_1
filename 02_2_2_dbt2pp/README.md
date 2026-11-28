# 2.2.2 DBT-2++

DBT-2++ (Ports và Grittner, 2012) là TPC-C có thêm transaction Credit Check để sinh bất thường dưới SI.
CSDL gồm 8 bảng, 6 loại transaction: New Order, Payment, Credit Check, Delivery và hai loại chỉ đọc là
Order Status, Stock Level. Thử với 10 warehouse, 4 worker, tỉ lệ transaction chỉ đọc 0, 20, 40, 60, 80,
100% và tỉ lệ chuẩn (`std`), ở 5 cấu hình: `pg-si`, `pg-ssi`, `pg-ssi-noro` (SSI nhưng không khai báo
`READ ONLY` cho transaction chỉ đọc), `my-rr`, `my-ser`. Mỗi điểm đo chạy 60 giây, 3 lần, lấy trung vị.

```
script/
  dbt2pp.py        nạp dữ liệu, chạy benchmark, xóa dữ liệu (load / run / drop)
  SSI03_*.sql      kịch bản Credit Check để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/           results/ (hai lần đo PG và MySQL), results_pg.log, results_my.log
```

## Chạy

Cần instance tmpfs dựng bằng `02_2_1_sibench/script/tmpfs_db.sh start all`.

```bash
cd script
python dbt2pp.py load --engine pg --warehouses 10
python dbt2pp.py run pg-si pg-ssi pg-ssi-noro > results_pg.log 2>&1
python dbt2pp.py load --engine my --warehouses 10
MYSQL_PWD=... python dbt2pp.py run my-rr my-ser > results_my.log 2>&1
```

## Kết quả

- SSI chênh SI không đáng kể: thông lượng SSI/SI 0,95-1,03 ở mọi tỉ lệ chỉ đọc, lần thử bị hủy không quá 0,2%.
- Khai báo `READ ONLY` có ích khi toàn transaction chỉ đọc: ở 100% chỉ đọc, `pg-ssi-noro` chỉ bằng 0,88
  lần SI, còn `pg-ssi` bằng 1,01 lần.
- MySQL SERIALIZABLE so với REPEATABLE READ là 0,91-1,09 lần, không có lần hủy nào. Độ trễ p95 của MySQL
  SERIALIZABLE cao nhất trong các cấu hình và giảm dần khi tỉ lệ chỉ đọc tăng, vì ít phải chờ khóa ghi hơn.

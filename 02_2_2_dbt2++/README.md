# 2.2.2 DBT-2++

DBT-2++ (Ports và Grittner, 2012) là TPC-C có thêm transaction Credit Check để sinh bất thường dưới SI.
CSDL gồm 8 bảng, 6 loại transaction: New Order, Payment, Credit Check, Delivery và hai loại chỉ đọc là
Order Status, Stock Level. Thử với 10 warehouse, 4 worker, tỉ lệ transaction chỉ đọc 0, 20, 40, 60, 80,
100% và tỉ lệ chuẩn (`std`), ở 4 cấu hình. Mỗi điểm đo chạy 60 giây trên tmpfs, lặp 5 lần, lấy trung vị.

## Thuật ngữ

| Cơ chế | Tên cấu hình trong script | Ý nghĩa |
|---|---|---|
| SI | `pg-si` | Cơ chế Snapshot isolation, tức mức cô lập `REPEATABLE READ` của PostgreSQL |
| SSI | `pg-ssi` | Cơ chế Serializable snapshot isolation, tức mức cô lập `SERIALIZABLE` của PostgreSQL |
| SSI (no read only) | `pg-ssi-noro` | SSI nhưng tắt chế độ Read Only, tức không khai báo `READ ONLY` cho transaction chỉ đọc |
| 2PL | `my-ser` | Cơ chế Lock-based, tức mức cô lập `SERIALIZABLE` của MySQL với `autocommit=0` (mọi `SELECT` trong transaction để lại khóa shared) |

```
script/
  dbt2pp.py        nạp dữ liệu, chạy benchmark, xóa dữ liệu (load / run / drop)
  SSI03_*.sql      kịch bản Credit Check để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/           kết quả 5 lần lặp (seed 42-46) dùng trong báo cáo
  summary.csv      trung vị qua 5 lần lặp, mỗi dòng một tổ hợp (cấu hình, tỉ lệ chỉ đọc, worker)
  spread.csv       chỉ số chính của từng lần lặp, trung vị 3 lần đầu so với 5 lần
  runs.jsonl       số đo đầy đủ của từng lần chạy
figures/
  dbt2pp_throughput.pdf, dbt2pp_p95_latency.pdf   trung vị 5 lần lặp, không gồm điểm `std`
```

## Chạy

Cần instance tmpfs dựng bằng `02_2_1_sibench/script/tmpfs_db.sh start all`.

```bash
cd script
python dbt2pp.py load --engine pg --warehouses 10
python dbt2pp.py run pg-si pg-ssi pg-ssi-noro --reps 5 > results_pg.log 2>&1
python dbt2pp.py load --engine my --warehouses 10
python dbt2pp.py run my-ser --reps 5 > results_my.log 2>&1
```

## Kết quả

Thí nghiệm được thực hiện trên máy tính hệ điều hành Ubuntu, vi xử lý Intel Core i5-12500H (2.50 GHz),
16 GB RAM. Dữ liệu được đặt trong hệ thống tệp trong bộ nhớ (tmpfs) để hạn chế tác động từ việc ghi dữ
liệu ra đĩa.

- **SI và SSI** chênh lệch không đáng kể (SSI/SI 0,95-1,01): SI cao nhất ở 0, 60, 80%; SSI cao nhất ở 40,
  100%.
- **SSI (no read only)** nhìn chung thấp hơn SI và SSI, trừ mức 20% (cao nhất, 3.672 giao dịch/s). Ở 100%
  chỉ đọc nó chỉ bằng 0,88 lần SSI, cho thấy tối ưu `READ ONLY` của PostgreSQL có hiệu quả.
- **2PL** có throughput thấp nhất ở cả 6 mức, chỉ bằng 0,34-0,53 lần SSI, do phải chờ khóa.
- **p95 latency:** ba cấu hình PostgreSQL gần như tương đương. 2PL luôn cao nhất và giảm dần khi tỉ lệ chỉ
  đọc tăng (ít chờ khóa exclusive hơn), nhưng ở 100% vẫn cao hơn hẳn.
- Kết luận: thay SI bằng SSI trong tình huống phức tạp như DBT2++ không đánh đổi nhiều hiệu năng.

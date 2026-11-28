# 2.2.1 SIBench

SIBench theo Ports và Grittner (2012): bảng `sibench(k, v)` có N dòng. Mỗi request là một transaction,
50% là truy vấn quét cả bảng tìm khóa có giá trị nhỏ nhất, 50% là cập nhật giá trị của một khóa ngẫu
nhiên. Thử với N = 10, 100, 1.000, 10.000 và 1, 4, 16 worker, ở 4 cấu hình: `pg-si` (REPEATABLE READ),
`pg-ssi` (SERIALIZABLE), `my-ser-ac0` và `my-ser-ac1` (MySQL SERIALIZABLE, tắt / bật autocommit). Mỗi
điểm đo chạy 60 giây, 3 lần, lấy trung vị.

```
script/
  sibench.py       chạy benchmark, ghi runs.jsonl và summary.csv
  tmpfs_db.sh      dựng instance PostgreSQL (5433) và MySQL (3307) trên /dev/shm, dùng chung cho chương 2
  SSI02_*.sql      kịch bản rút gọn để chạy tay trên pgAdmin / MySQL Workbench
ket_qua/
  results/20261127-011533-tmpfs/   lần đo dùng trong báo cáo (summary.csv, runs.jsonl, meta.json)
  results_full_run.log
```

## Chạy

```bash
cd script
./tmpfs_db.sh start all
MYSQL_PWD=... python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs
```

## Kết quả

- SSI có thông lượng gần bằng SI, trừ khi bảng nhỏ và nhiều worker. Ở N = 10 với 16 worker, SSI chỉ đạt
  0,24 lần SI và 68% lần thử bị hủy; ở N = 100 với 16 worker là 0,45 lần. Từ N = 1.000 trở lên SSI gần
  như không bị hủy.
- MySQL `autocommit=0` có thông lượng thấp nhất vì truy vấn quét bảng phải đặt khóa chia sẻ lên từng dòng.
  Ở N = 1.000 và 10.000, cấu hình này chỉ bằng 0,11-0,48 lần `autocommit=1`, và p95 tăng theo N, tới
  38,6 ms ở N = 10.000 với 16 worker (SSI: 2,4 ms).
- Bật autocommit thì truy vấn đọc snapshot, không khóa, nên MySQL đạt thông lượng khá tốt, nhưng vẫn thấp
  hơn SI và SSI ở hầu hết các điểm đo.

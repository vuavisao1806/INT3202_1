# 2.2.1 SIBench

SIBench theo Ports và Grittner (2012): bảng `sibench(k, v)` có N dòng. Mỗi request là một transaction,
50% là truy vấn quét cả bảng tìm khóa có giá trị nhỏ nhất, 50% là cập nhật giá trị của một khóa ngẫu
nhiên. Thử với N = 10, 100, 1.000, 10.000 và 1, 4, 16 worker, ở 4 cấu hình: `pg-si` (REPEATABLE READ),
`pg-ssi` (SERIALIZABLE), `my-ser-ac0` và `my-ser-ac1` (MySQL SERIALIZABLE, tắt / bật autocommit). Mỗi
điểm đo chạy 60 giây trên tmpfs, lặp 5 lần, lấy trung vị.

```
script/
  sibench.py       chạy benchmark, ghi runs.jsonl và summary.csv
  tmpfs_db.sh      dựng instance PostgreSQL (5433) và MySQL (3307) trên /dev/shm, dùng chung cho chương 2
  SSI02_*.sql      kịch bản rút gọn để chạy tay trên pgAdmin / MySQL Workbench
  SSI06_*.sql      vì sao bảng nhỏ bị hủy nhiều: Seq Scan (N <= 100) so với Index Scan (N >= 1.000)
ket_qua/           kết quả 5 lần lặp (seed 42-46) dùng trong báo cáo
  summary.csv      trung vị qua 5 lần lặp, mỗi dòng một tổ hợp (cấu hình, N, worker)
  spread.csv       chỉ số chính của từng lần lặp, trung vị 3 lần đầu so với 5 lần
  runs.jsonl       số đo đầy đủ của từng lần chạy
figures/
  sibench_throughput.pdf, sibench_p95_latency.pdf   trung vị 5 lần lặp
```

5 lần lặp gồm lượt gốc 3 lần (seed 42-44) và 2 lần chạy thêm (seed 45-46), ghép lại và đánh số lần lặp
liên tiếp.

## Chạy

```bash
cd script
./tmpfs_db.sh start all
MYSQL_PWD=... python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs --warmup 15 --duration 60 --reps 3
MYSQL_PWD=... python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs --warmup 15 --duration 60 --reps 2 --seed 45 --out results_extra
```

## Kết quả

- SSI có thông lượng gần bằng SI, trừ khi bảng nhỏ và nhiều worker. Ở N = 10 với 16 worker, SSI chỉ đạt
  0,28 lần SI và 68% lần thử bị hủy; ở N = 100 với 16 worker là 0,45 lần. Từ N = 1.000 trở lên SSI gần
  như không bị hủy (0,1%). Nguyên nhân: với N <= 100, PostgreSQL chạy lệnh cập nhật bằng Seq Scan nên
  SIReadLock phủ cả bảng; từ N = 1.000 lệnh này dùng Index Scan (xem `SSI06_*.sql`).
- Điểm N = 10, 16 worker của SSI dao động mạnh giữa các lần lặp (9.744 đến 36.446 giao dịch/s); trung vị
  là 11.277.
- MySQL `autocommit=0` có thông lượng thấp nhất vì truy vấn quét bảng phải đặt khóa chia sẻ lên từng dòng.
  Ở N = 1.000 và 10.000, cấu hình này chỉ bằng 0,11-0,47 lần `autocommit=1`, và p95 tăng theo N, tới
  38,4 ms ở N = 10.000 với 16 worker (SSI: 2,4 ms).
- Bật autocommit thì truy vấn đọc snapshot, không khóa, nên MySQL đạt thông lượng khá tốt, nhưng vẫn thấp
  hơn cả SI và SSI ở 8 trên 12 điểm đo.

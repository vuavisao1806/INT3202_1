# 2.2.1 SIBench

SIBench theo Ports và Grittner (2012): bảng `sibench(k, v)` có N dòng. Mỗi request là một transaction,
50% là truy vấn quét cả bảng tìm khóa có giá trị nhỏ nhất, 50% là cập nhật giá trị của một khóa ngẫu
nhiên. Thử với N = 10, 100, 1.000, 10.000 và 1, 4, 16 worker, ở 4 cấu hình. Mỗi điểm đo chạy 60 giây
trên tmpfs, lặp 5 lần, lấy trung vị.

## Thuật ngữ

| Cơ chế | Tên cấu hình trong script | Ý nghĩa |
|---|---|---|
| SI | `pg-si` | Cơ chế Snapshot isolation, tức mức cô lập `REPEATABLE READ` của PostgreSQL |
| SSI | `pg-ssi` | Cơ chế Serializable snapshot isolation, tức mức cô lập `SERIALIZABLE` của PostgreSQL |
| 2PL + autocommit=0 | `my-ser-ac0` | Cơ chế Lock-based, tức mức cô lập `SERIALIZABLE` của MySQL với `autocommit=0`: truy vấn đọc để lại khóa shared |
| 2PL + autocommit=1 | `my-ser-ac1` | Như trên nhưng `autocommit=1`: truy vấn đọc đơn lẻ dùng snapshot, không để lại khóa |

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

## Chạy

```bash
cd script
./tmpfs_db.sh start all
python sibench.py pg-si pg-ssi my-ser-ac0 my-ser-ac1 --storage tmpfs --warmup 15 --duration 60 --reps 5
```

## Kết quả

Thí nghiệm được thực hiện trên máy tính hệ điều hành Ubuntu, vi xử lý Intel Core i5-12500H (2.50 GHz),
16 GB RAM. Dữ liệu được đặt trong hệ thống tệp trong bộ nhớ (tmpfs) để hạn chế tác động từ việc ghi dữ
liệu ra đĩa.

- **SI** có throughput cao nhất ở 10/12 điểm đo: SI có lợi khi có nhiều xung đột đọc-ghi.
- **SSI** gần bằng SI, trừ 4 điểm N = 10 và 100 với 4 và 16 worker (chỉ còn 0,28-0,62 lần SI, 470 nghìn
  đến 1,27 triệu lần abort/retry). Với N <= 100, lệnh cập nhật dùng Seq Scan nên SIReadLock đặt trên cả bảng.
  Khi đó mỗi lần đọc bảng tạo cạnh đọc-ghi với mọi lần ghi, dẫn tới chu trình và hủy transaction, phần lớn
  là dương tính giả. Một phần nhỏ đến từ hai transaction cùng ghi một dòng. Từ N = 1.000, lệnh cập nhật
  dùng Index Scan nên tình trạng này hết (xem `SSI06_*.sql`).
- **2PL, autocommit=1:** truy vấn đọc dùng snapshot, không để lại khóa shared, nên throughput khá cao (cao
  nhất ở N = 10, 16 worker) nhưng vẫn thấp hơn cả SI và SSI ở 8/12 điểm đo.
- **2PL, autocommit=0:** throughput thấp nhất ở mọi điểm, trừ N = 10, 16 worker, vì truy vấn đọc để lại
  khóa shared nên lệnh cập nhật phải chờ.
- **p95 latency:** SI, SSI và 2PL autocommit=1 gần như tương đương. 2PL autocommit=0 cao nhất ở hầu hết các
  điểm và tăng theo N.

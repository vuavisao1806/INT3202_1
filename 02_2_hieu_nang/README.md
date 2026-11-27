# 2.2 Hiệu năng SSI trong PostgreSQL và Locking trong MySQL

So PostgreSQL SERIALIZABLE (SSI) với MySQL SERIALIZABLE (khóa), mỗi hệ so với mức REPEATABLE READ của
chính nó, vì PostgreSQL chạy trong Docker còn MySQL cài thẳng nên số tuyệt đối giữa hai hệ không so
trực tiếp được. Ngoài thông lượng còn đo số lần bị hủy và chạy lại, thời gian chờ khóa, độ trễ p95.

| Thư mục | Thử nghiệm | Ứng với |
|---|---|---|
| `benchbase_smallbank` | SmallBank (BenchBase, có sửa) + một phiên báo cáo `READ ONLY` chạy song song | 2.2.1 tải đọc nhiều (lợi cho SSI) |
| `benchbase_smallbank` (`quet_nong_ghi.py`) | ghi dồn vào ít tài khoản nóng | 2.2.2 tranh chấp ghi (lợi cho Locking) |
| `python_sibench_hang_nong` | SIBench tự viết và "hàng nóng", bản đo đầu tiên | 2.2.1 và 2.2.2 (bản nháp) |
| `ssi_vs_si` | bộ thí nghiệm của thành viên khác: SIBench, SmallBank, DBT-2++, bán vé | 2.2.1 và 2.2.2 |

Số liệu của mình nằm trong `ket_qua/`, số liệu gốc của bộ `ssi_vs_si` nằm trong `script/ssi_vs_si/*/results/`
(chạy trên Ubuntu, dữ liệu để trên tmpfs). Mỗi thư mục con của `ssi_vs_si` có README riêng.

## Chạy

BenchBase lấy ở https://github.com/cmu-db/benchbase (commit 33c0047), áp `smallbank_mo_rong.patch`, build
`mvn -B clean package -P postgres -DskipTests` (rồi `-P mysql`), giải nén bản build vào thư mục mà biến
`BENCHBASE_DIST` trỏ tới (`benchbase-postgres/`, `benchbase-mysql/`).

```bash
cd script/benchbase_smallbank
python chay_smallbank.py nap pg 0.01 && python chay_smallbank.py nap my 0.01   # 10.000 khách
python quet_smallbank_3.py dot3 4 15        # độ phủ báo cáo 0/1/10/25/50/100%, 4 lần x 15 s
python tong_hop_3.py dot3 --ve hinh
python quet_nong_ghi.py nong_ghi 1 10 && python tong_hop_nong_ghi.py nong_ghi

cd ../python_sibench_hang_nong
python 03_do_chinh_thuc_sibench.py 8 1000 30
python 04_thu_hang_nong.py 8 20 5
```

Bộ `ssi_vs_si` chạy theo README trong từng thư mục con (viết cho Linux).

## Kết quả chính

SmallBank + báo cáo (`ket_qua/benchbase_smallbank/dot3_do_phu_bao_cao/tong_hop.md`, hình trong `hinh/`).
Khi phiên báo cáo phủ từ 0 đến 100% số tài khoản, PostgreSQL SER chỉ chậm hơn RR tối đa 6,4%, các phiên gần như
không phải chờ (0,1% thời gian), cái giá dồn vào chính báo cáo (bị hủy tới 5%). MySQL SER chậm hơn RR
7% rồi tới 83%, phiên bị chặn tới 57,5% thời gian, báo cáo bị bỏ đói từ mức phủ 1% (số báo cáo/giây giảm
59-96%), và ở mức phủ cao thì sinh deadlock.

Ghi dồn vào ít tài khoản nóng (`thu_nong_ghi`, 1 lần x 10 s). 90% lượt ghi vào 1 tài khoản: PostgreSQL
hủy 73% lần thử ở RR và 80% ở SER, còn MySQL RR xếp hàng chờ nên không hủy lần nào, SER hủy 26% (deadlock).
Phần lớn lần hủy của PostgreSQL đến từ quy tắc snapshot (có cả ở RR), không phải từ SSI.

Bộ `ssi_vs_si` của thành viên khác (trung vị 3 lần):

- SIBench: bảng càng nhỏ thì SSI hủy càng nhiều. 10 dòng, 16 worker: SSI chỉ đạt 0,24 lần SI, 68% lần
  thử bị hủy; từ 1.000 dòng trở lên gần như không hủy. MySQL SERIALIZABLE khi tắt autocommit (lệnh
  `SELECT` thành khóa chia sẻ) chỉ còn 0,11-0,48 lần so với bật autocommit ở bảng 1.000-10.000 dòng.
- SmallBank và DBT-2++: SSI/SI trong khoảng 0,95-1,24 và 0,95-1,03, MySQL SER/RR 0,91-1,09, tức hai mức
  gần như không khác nhau.
- Bán vé kiểu đếm (counter): khi đông người, MySQL xếp hàng chờ khóa và thắng. Ở 64 worker MySQL bán nhanh
  gấp 2,6 lần (cheap) đến 5,3 lần (expensive) so với PostgreSQL SSI, không yêu cầu nào thất
  bại, trong khi PostgreSQL hủy 75-77% lần thử.
- Bán vé kiểu đếm rồi thêm (count-insert): SI bán vượt số vé (tới 74 vé ở 64 worker), SSI và MySQL
  SERIALIZABLE không bán vượt.

`ssi_vs_si/chay_windows/` là lần chạy lại bộ này trên máy Windows (lưới rút gọn, dừng giữa chừng nên
chưa có DBT-2++ và phần lớn bán vé). Các kết quả định tính khớp với bản gốc, bảng đặt cạnh nhau ở
`chay_windows/ket_qua/doi_chieu.md`.

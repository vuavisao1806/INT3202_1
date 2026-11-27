# Demo anomaly: write skew "hai bác sĩ trực"

Kịch bản lấy từ Ports & Grittner (2012), §2.1.1, Hình 1.

- **Ràng buộc:** lúc nào cũng phải còn ít nhất 1 bác sĩ đang trực.
- **Giao dịch:** đếm số bác sĩ đang trực, nếu còn ≥ 2 người thì cho bác sĩ của mình nghỉ.
- **Lịch chạy cố định:** cả hai giao dịch đọc xong rồi mới có bên nào ghi.

```
T1: BEGIN    T1: SELECT COUNT(*) ... → 2
T2: BEGIN    T2: SELECT COUNT(*) ... → 2
T1: UPDATE ... 'Alice'    T2: UPDATE ... 'Bob'
T1: COMMIT   T2: COMMIT
```

Giao dịch nào bị hủy thì được chạy lại toàn bộ (gồm cả bước đọc và quyết định), đúng như khuyến nghị ở PostgreSQL §13.5.

## Hai cách chạy

| Cách | File | Dùng khi |
|---|---|---|
| Tự động | `write_skew.py` | Cần log có mốc thời gian, tự chạy lại giao dịch bị hủy, kết quả lặp lại y hệt giữa các lần chạy |
| Thủ công từng bước | `SSI01_Write_Skew_PostgreSQL_pgAdmin.sql` | Tự quan sát hoặc chụp màn hình trên pgAdmin 4 |
| Thủ công từng bước | `SSI01_Write_Skew_MySQL_Workbench.sql` | Tự quan sát hoặc chụp màn hình trên MySQL Workbench |

Hai file `.sql` trình bày theo mẫu `samples/L6_Transactions_Concurrency_Lab.sql`:

- **Không chạy từ trên xuống.** Chỉ chạy từng khối có tên.
- **`SECTION 00R`:** tạo lại bảng, phải chạy trước mỗi section.
- **Nhãn bước:** `A1 [SESSION A]`, `B1 [SESSION B]` cho hai phiên, và `C1 [SESSION C]` cho phiên quan sát (tùy chọn).
- **Chú thích:** `PAUSE` / `Go to ...` cho biết bước tiếp theo, `EXPECT` là kết quả dự kiến.
- **Hai kết nối riêng:** Session A và Session B phải là hai kết nối khác nhau. Kiểm tra bằng `pg_backend_pid()` hoặc `CONNECTION_ID()`.

| Section | PostgreSQL (pgAdmin) | MySQL (Workbench) |
|---|---|---|
| A | Write skew ở REPEATABLE READ | Write skew ở REPEATABLE READ |
| B | SERIALIZABLE: lỗi 40001 lúc COMMIT, quan sát `pg_locks` | SERIALIZABLE, `autocommit=0`: UPDATE bị treo, deadlock 1213, quan sát `data_locks` và `sys.innodb_lock_waits` |
| C | Reader không chặn writer | SERIALIZABLE, `autocommit=1`: vẫn xảy ra write skew |
| D | (không có) | Reader `READ ONLY` vẫn chặn writer, còn SELECT độc lập thì không |

File pgAdmin đã được kiểm tra bằng cách chạy lại đúng thứ tự từng bước trên PostgreSQL 18.7. Mọi dòng `EXPECT` đều khớp. File Workbench cũng đã được kiểm tra theo cách tương tự trên MySQL 26.10.0, chạy trên instance tmpfs ở `127.0.0.1:3307`. Mọi dòng `EXPECT` đều khớp, kể cả bước UPDATE bị treo, deadlock `1213` và mục "LATEST DETECTED DEADLOCK".

Kết quả của script cho MySQL được lưu ở `result_my.txt`. Lệnh chạy:

```bash
.venv/bin/python write_skew.py my-rr my-ser my-ser-ac1 --my-port 3307 --my-password ''
```

## Các cấu hình

| Tên | Hệ, mức cô lập | Ranh giới giao dịch |
|---|---|---|
| `pg-rr` | PostgreSQL REPEATABLE READ (SI) | `BEGIN ... COMMIT` |
| `pg-ser` | PostgreSQL SERIALIZABLE (SSI) | `BEGIN ... COMMIT` |
| `my-rr` | InnoDB REPEATABLE READ | `autocommit=0` ... `COMMIT` |
| `my-ser` | InnoDB SERIALIZABLE | `autocommit=0` ... `COMMIT` |
| `my-ser-ac1` | InnoDB SERIALIZABLE | `autocommit=1`: SELECT và UPDATE là **hai giao dịch riêng** |

## Kết quả dự kiến (sẽ xác nhận khi chạy thật)

| Cấu hình | Điều xảy ra | Còn trực |
|---|---|---|
| `pg-rr` | Cả hai cùng commit, xảy ra write skew | 0 ❌ |
| `pg-ser` | Không ai bị chặn. SSI phát hiện cấu trúc rw nguy hiểm, một giao dịch nhận lỗi `40001`. Khi chạy lại, nó thấy chỉ còn 1 người nên không nghỉ | 1 ✅ |
| `my-rr` | Đọc snapshot không khóa, cả hai cùng commit | 0 ❌ |
| `my-ser` | Hai SELECT lấy khóa S (next-key) trên cả hai dòng. UPDATE của T1 **phải chờ**, UPDATE của T2 tạo vòng chờ nên InnoDB báo **deadlock `1213`** và hủy một giao dịch. Khi chạy lại, giao dịch đó thấy 1 người | 1 ✅ |
| `my-ser-ac1` | Mỗi câu tự commit, nên SERIALIZABLE không bảo vệ được cặp đọc rồi ghi | 0 ❌ |

Ý nghĩa cho báo cáo:

- **`pg-ser` và `my-ser`:** cả hai đều giữ đúng ràng buộc, nhưng bằng hai cơ chế khác nhau.
  - PostgreSQL: không ai phải chờ, phát hiện vi phạm rồi hủy (abort) một giao dịch.
  - InnoDB: chặn bằng khóa, dẫn đến deadlock, rồi hủy một giao dịch.
- **`my-ser-ac1`:** cho thấy lợi ích "đọc snapshot không khóa" của `autocommit=1` chỉ an toàn khi nghiệp vụ gói gọn trong **một** câu SQL.

## Cài đặt (làm một lần)

1. Cài Python driver:

```bash
cd demo_anomaly && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

2. Cài MySQL server:

```bash
sudo apt install mysql-server
```

3. Tạo user và database cho MySQL. Thay `ssi_pw` bằng mật khẩu của bạn:

```bash
sudo mysql -e "CREATE DATABASE ssi_demo; CREATE USER 'ssi'@'localhost' IDENTIFIED BY 'ssi_pw'; GRANT ALL ON ssi_demo.* TO 'ssi'@'localhost';"
```

4. PostgreSQL: database `ssi_demo` đã được tạo sẵn. Script kết nối bằng `user=postgres` và lấy mật khẩu từ `~/.pgpass`.

## Chạy

Chạy cả 5 cấu hình (mật khẩu MySQL lấy từ biến môi trường `MYSQL_PWD`):

```bash
MYSQL_PWD='ssi_pw' .venv/bin/python write_skew.py | tee result.txt
```

Chỉ chạy một số cấu hình:

```bash
.venv/bin/python write_skew.py pg-rr pg-ser
```

Các tùy chọn khác:

- `--pg-dsn`, `--my-host`, `--my-port`, `--my-user`, `--my-db`: thông tin kết nối.
- `--block-threshold`: số giây chờ trước khi ghi nhận một câu lệnh là "ĐANG CHỜ KHÓA". Mặc định 1 giây.
- `--lock-wait-timeout`: giá trị `innodb_lock_wait_timeout`. Mặc định 10 giây.

Mỗi dòng log gồm: thời điểm (ms), phiên, câu lệnh, rồi kết quả hoặc lỗi. Thời gian chờ được in ra khi vượt ngưỡng.

# 2.1 Ví dụ write skew

Kịch bản "bác sĩ trực" của Ports và Grittner (2012): luôn phải còn ít nhất 1 bác sĩ trực. Hai transaction
cùng đếm thấy 2 người đang trực, rồi mỗi bên cho một người khác nhau nghỉ. Kịch bản chạy ở 5 cấu hình:
PostgreSQL REPEATABLE READ (SI), PostgreSQL SERIALIZABLE (SSI), MySQL REPEATABLE READ, MySQL SERIALIZABLE
với `autocommit=0` và với `autocommit=1`.

```
script/
  write_skew.py         chạy kịch bản tự động, in diễn biến từng bước
  SSI01_*.sql           cùng kịch bản để chạy tay trên pgAdmin / MySQL Workbench (hai cửa sổ)
  requirements.txt      thư viện Python dùng chung cho cả chương 2
ket_qua/                result_pg.txt, result_my.txt
```

## Chạy

```bash
pip install -r script/requirements.txt
python script/write_skew.py pg-rr pg-ser                          # PG_DSN mặc định dbname=ssi_demo
MYSQL_PWD=... python script/write_skew.py my-rr my-ser my-ser-ac1
```

## Kết quả

| Cấu hình | Transaction bị hủy | Còn trực | Kết luận |
|---|---|---|---|
| PostgreSQL REPEATABLE READ | không | 0 | vi phạm quy tắc |
| PostgreSQL SERIALIZABLE | T2, lỗi 40001 | 1 | giữ được, T2 chạy lại thì thấy chỉ còn 1 người |
| MySQL REPEATABLE READ | không | 0 | vi phạm quy tắc |
| MySQL SERIALIZABLE, `autocommit=0` | T2, deadlock 1213 | 1 | giữ được |
| MySQL SERIALIZABLE, `autocommit=1` | không | 0 | vi phạm quy tắc |

SI để lọt write skew vì hai transaction ghi vào hai dòng khác nhau. SSI phát hiện vòng phụ thuộc đọc-ghi
và hủy một bên. MySQL SERIALIZABLE chặn được nhờ khóa chia sẻ khi đọc, nhưng chỉ khi tắt autocommit; bật
autocommit thì lệnh `SELECT` đọc snapshot, không khóa nên vẫn lọt.

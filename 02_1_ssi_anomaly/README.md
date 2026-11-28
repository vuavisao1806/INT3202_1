# 2.1 Ví dụ bất thường của Snapshot Isolation: bán vượt vé

Show "Anh trai say hai" có 60 vé và đã bán 59. Hai người mua T1 (user `001`) và T2 (user `002`) cùng chạy
một transaction: đếm số vé đã bán, nếu còn dưới 60 thì chèn một vé cho mình. Lịch chạy giống hình
"Snapshot isolation" trong báo cáo:

```
T1: x <- SELECT COUNT(*) FROM ticket WHERE ticket_name = 'Anh trai say hai'     -- 59
T2: x <- SELECT COUNT(*) FROM ticket WHERE ticket_name = 'Anh trai say hai'     -- 59
T1: IF x < 60 THEN INSERT INTO ticket (user_id, ticket_name) VALUES ('001', ...); COMMIT
T2: IF x < 60 THEN INSERT INTO ticket (user_id, ticket_name) VALUES ('002', ...); COMMIT
```

Kịch bản chạy trên PostgreSQL ở hai mức cô lập: REPEATABLE READ (Snapshot Isolation, SI) và SERIALIZABLE
(Serializable Snapshot Isolation, SSI).

```
script/
  si_anomaly.py                                   chạy kịch bản tự động, in diễn biến từng bước
  SSI01_SI_Anomaly_Ticket_PostgreSQL_pgAdmin.sql  cùng kịch bản để chạy tay trên pgAdmin (hai tab)
  requirements.txt                                thư viện Python dùng chung cho cả chương 2
ket_qua/                                          result_pg.txt
```

## Chạy

```bash
pip install -r script/requirements.txt
python script/si_anomaly.py                        # PG_DSN mặc định: host=localhost port=5432 user=postgres dbname=ssi_demo
```

Chạy tay: mở `script/SSI01_SI_Anomaly_Ticket_PostgreSQL_pgAdmin.sql` trong hai tab Query Tool của pgAdmin
(Session A = T1, Session B = T2) và làm theo từng bước `A0`, `A1`, `B0`, `B1`, ... trong file.

## Kết quả

| Mức cô lập | Transaction bị hủy | Số vé đã bán | Kết luận |
|---|---|---|---|
| REPEATABLE READ (SI) | không | 61 | bán vượt |
| SERIALIZABLE (SSI) | T2, lỗi 40001 ngay ở `INSERT` | 60 | đúng, T2 chạy lại thì thấy đã hết vé |

SI để lọt bất thường vì hai transaction chèn hai dòng khác nhau, không ghi chung dòng nào, nên luật
first-updater-wins không áp dụng. Thứ hai bên xung đột là vị từ "các vé của show này" (phantom): mỗi bên
quyết định dựa trên một snapshot không chứa vé của bên kia.

SSI ghi lại những gì mỗi transaction đã đọc (SIReadLock). T2 đọc tập vé mà T1 đã ghi (T2 →rw T1), T1 đọc
tập vé mà T2 đang ghi (T1 →rw T2). Hai cạnh đọc-ghi tạo thành vòng, T1 đã commit nên SSI hủy T2 với lỗi
`could not serialize access due to read/write dependencies among transactions` (*"Canceled on
identification as a pivot, during write"*). T2 chạy lại thì đếm được 60 vé và không mua.

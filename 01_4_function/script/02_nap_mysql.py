"""Chép đúng dữ liệu của 3 CSDL PostgreSQL fnlab_* sang MySQL để hai bên đo trên cùng bộ dữ liệu.

PostgreSQL --COPY CSV--> E:/mysql/Uploads/fnlab/*.csv --LOAD DATA INFILE--> MySQL
(E:/mysql/Uploads là secure_file_priv của MySQL trên máy). File CSV bị xóa sau khi nạp.
"""
import os
import subprocess
import time

from ket_noi import KICH_THUOC, mysql

UPLOAD = r"E:\mysql\Uploads\fnlab"
BANG = ["customers", "products", "orders", "order_items"]

SCHEMA = """
CREATE TABLE customers (
  customer_id INT PRIMARY KEY, full_name VARCHAR(100) NOT NULL, city VARCHAR(50) NOT NULL,
  segment VARCHAR(30) NOT NULL, created_at DATE NOT NULL);
CREATE TABLE products (
  product_id INT PRIMARY KEY, product_name VARCHAR(100) NOT NULL, category VARCHAR(50) NOT NULL,
  unit_price DECIMAL(12,0) NOT NULL);
CREATE TABLE orders (
  order_id BIGINT PRIMARY KEY, customer_id INT NOT NULL, order_date DATETIME(6) NOT NULL,
  status VARCHAR(20) NOT NULL,
  KEY (customer_id), KEY (order_date),
  FOREIGN KEY (customer_id) REFERENCES customers (customer_id));
CREATE TABLE order_items (
  order_id BIGINT NOT NULL, line_no INT NOT NULL, product_id INT NOT NULL, quantity INT NOT NULL,
  unit_price DECIMAL(12,0) NOT NULL,
  PRIMARY KEY (order_id, line_no), KEY (product_id),
  FOREIGN KEY (order_id) REFERENCES orders (order_id),
  FOREIGN KEY (product_id) REFERENCES products (product_id));
"""


def main():
    os.makedirs(UPLOAD, exist_ok=True)
    for ten, _ in KICH_THUOC:
        db = f"fnlab_{ten}"
        t0 = time.time()
        c = mysql()
        cur = c.cursor()
        cur.execute(f"DROP DATABASE IF EXISTS {db}")
        cur.execute(f"CREATE DATABASE {db} CHARACTER SET utf8mb4")
        cur.execute(f"USE {db}")
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                cur.execute(stmt)
        cur.execute("SET foreign_key_checks = 0")
        for bang in BANG:
            path = os.path.join(UPLOAD, f"{db}_{bang}.csv")
            with open(path, "wb") as f:
                subprocess.run(["docker", "exec", "hqtcsdl-pg16", "psql", "-U", "postgres", "-d", db,
                                "-c", f"\\copy {bang} TO STDOUT WITH (FORMAT csv)"],
                               stdout=f, check=True)
            cur.execute(f"LOAD DATA INFILE '{path.replace(chr(92), '/')}' INTO TABLE {bang} "
                        "CHARACTER SET utf8mb4 FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '\"' "
                        "LINES TERMINATED BY '\\n'")
            cur.execute(f"SELECT COUNT(*) FROM {bang}")
            print(db, bang, cur.fetchone()[0], flush=True)
            os.remove(path)
        cur.execute("SET foreign_key_checks = 1")
        cur.execute("ANALYZE TABLE customers, products, orders, order_items")
        cur.fetchall()
        print(db, f"xong sau {time.time() - t0:.0f} s", flush=True)
        c.close()


if __name__ == "__main__":
    main()

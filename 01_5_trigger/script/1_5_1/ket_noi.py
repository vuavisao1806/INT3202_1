"""Thông tin kết nối dùng chung cho các script mục Trigger (1.5.1).

PostgreSQL: container Docker hqtcsdl-pg16 (cổng 5433, mật khẩu thử nghiệm 'pg').
MySQL: đọc từ biến môi trường MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD.
"""
import json
import os

import psycopg2
import pymysql


def pg(db="trglab"):
    c = psycopg2.connect(host="127.0.0.1", port=5433, user="postgres", password="pg", dbname=db)
    c.autocommit = True
    return c


def mysql(db="trglab"):
    e = {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}
    return pymysql.connect(host=e.get("MYSQL_HOST", "127.0.0.1"), port=int(e.get("MYSQL_PORT", 3306)),
                           user=e["MYSQL_USER"], password=e["MYSQL_PASS"], database=db,
                           charset="utf8mb4", autocommit=True, local_infile=False)

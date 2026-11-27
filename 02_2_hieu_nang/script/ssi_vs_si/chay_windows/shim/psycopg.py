"""Lớp mỏng giả lập phần API psycopg 3 mà các script SSI_vs_SI dùng, chạy trên psycopg2 có sẵn.

Chỉ cài những gì script cần: connect(dsn, autocommit), cursor (execute / fetchone / fetchall /
description / rowcount / copy ... write_row), lỗi có thuộc tính sqlstate.
Khác psycopg 3 ở chỗ: tham số được ghép phía client (giống PyMySQL), không tự prepare câu lệnh.
"""
import io

import psycopg2

__version__ = "shim-psycopg2-" + psycopg2.__version__.split()[0]


class Error(Exception):
    """Bọc psycopg2.Error, giữ nguyên thông điệp; sqlstate = pgcode."""

    def __init__(self, orig):
        super().__init__(str(orig).strip())
        self.orig = orig
        self.sqlstate = getattr(orig, "pgcode", None)


def _fmt(v):
    if v is None:
        return "\\N"
    return str(v).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


class _Copy:
    CHUNK = 50_000

    def __init__(self, cur, sql):
        self.cur, self.sql, self.buf, self.n = cur, sql, io.StringIO(), 0

    def write_row(self, row):
        self.buf.write("\t".join(_fmt(v) for v in row) + "\n")
        self.n += 1
        if self.n >= self.CHUNK:
            self._flush()

    def _flush(self):
        if self.n:
            self.buf.seek(0)
            try:
                self.cur.copy_expert(self.sql, self.buf)
            except psycopg2.Error as e:
                raise Error(e) from None
        self.buf, self.n = io.StringIO(), 0

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if et is None:
            self._flush()
        return False


class Cursor:
    def __init__(self, c):
        self._c = c

    def execute(self, sql, params=None):
        try:
            self._c.execute(sql, params if params else None)
        except psycopg2.Error as e:
            raise Error(e) from None
        return self

    def executemany(self, sql, seq):
        try:
            self._c.executemany(sql, seq)
        except psycopg2.Error as e:
            raise Error(e) from None
        return self

    def fetchone(self):
        return self._c.fetchone()

    def fetchall(self):
        return self._c.fetchall()

    @property
    def description(self):
        return self._c.description

    @property
    def rowcount(self):
        return self._c.rowcount

    def copy(self, sql):
        return _Copy(self._c, sql)

    def close(self):
        self._c.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class Connection:
    def __init__(self, c):
        self._c = c

    def cursor(self):
        return Cursor(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


def connect(conninfo="", autocommit=False, **kw):
    try:
        c = psycopg2.connect(conninfo, **kw)
    except psycopg2.Error as e:
        raise Error(e) from None
    c.autocommit = autocommit
    return Connection(c)

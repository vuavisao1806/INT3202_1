-- ============================================================================
-- SSI04 | SMALLBANK: BALANCE -> WRITECHECK -> TRANSACTSAVING | MySQL 8.4+ / InnoDB (Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, empty password
--   (started with sibench/tmpfs_db.sh start my).
-- Sources: Cahill (2009) PhD thesis, Sections 2.8.2-2.8.4 (SmallBank, its
--          dangerous structure Bal -> WC -> TS -> Bal, WC is the pivot);
--          Fekete, O'Neil, O'Neil (2004) "A read-only transaction anomaly
--          under snapshot isolation" (the same three-transaction pattern).
-- Automated equivalent (full benchmark): smallbank.py run my-rr my-ser
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter / lightning icon).
-- THREE-session lab: THREE DISTINCT CONNECTIONS (Session A, B and C):
--   Workbench Home -> click the same connection tile THREE times (three tabs).
--   Verify with CONNECTION_ID(): the three numbers MUST differ.
-- While a statement waits for a lock, that Workbench tab shows "Running...".
--
-- ONE customer 'Alice' (custid 1): savings = 70, checking = 80 (total 150).
-- Session A = WriteCheck WC(Alice, 100): reads savings + checking;
--   if the total < 100 it takes 100 + $1 penalty from checking, else 100.
-- Session B = TransactSaving TS(Alice, -60): savings 70 -> 10 (not negative).
-- Session C = Balance Bal(Alice): READ ONLY, shows savings + checking.
-- The schedule: A reads (150 -> "no penalty"), B commits, C reads, A commits.
-- Serial outcomes that are possible:
--   WC, TS, Bal : WC no penalty, Bal shows 10 + (-20) = -10.
--   TS, Bal, WC : Bal shows 10 + 80 = 90 (< 100), then WC MUST charge the
--                 penalty -> checking = 80 - 101 = -21.
-- Non-serializable outcome: Bal showed 90 AND the final state has NO penalty
--   (checking = -20) -> cycle WC -rw-> TS -wr-> Bal -rw-> WC.
-- Sections: 00 -> 00R -> A (REPEATABLE READ) -> 00R -> B (SERIALIZABLE).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
CREATE DATABASE IF NOT EXISTS ssi_demo;
USE ssi_demo;
SELECT VERSION() AS mysql_version;
SHOW VARIABLES LIKE 'innodb_deadlock_detect';       -- EXPECT: ON

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
USE ssi_demo;
DROP TABLE IF EXISTS account, savings, checking;
CREATE TABLE account (name VARCHAR(64) PRIMARY KEY, custid INT NOT NULL UNIQUE) ENGINE=InnoDB;
CREATE TABLE savings (custid INT PRIMARY KEY, bal DECIMAL(15,2) NOT NULL) ENGINE=InnoDB;
CREATE TABLE checking (custid INT PRIMARY KEY, bal DECIMAL(15,2) NOT NULL) ENGINE=InnoDB;
INSERT INTO account VALUES ('Alice', 1);
INSERT INTO savings VALUES (1, 70.00);
INSERT INTO checking VALUES (1, 80.00);
-- CHECK query, used at the end of each section:
SELECT s.bal AS savings, c.bal AS checking, s.bal + c.bal AS total
FROM savings s JOIN checking c USING (custid) WHERE custid = 1;
-- EXPECT now: 70.00 | 80.00 | 150.00

-- ========== SECTION A: ANOMALY UNDER REPEATABLE READ ======================
-- A1 [SESSION A]: WriteCheck(Alice, 100) starts and reads
USE ssi_demo;
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 70.00
SELECT bal FROM checking WHERE custid = 1 FOR UPDATE;            -- EXPECT: 80.00
-- 70 + 80 = 150 >= 100 -> A decides: NO penalty, checking -= 100.
-- PAUSE A. Go to B1.

-- B1 [SESSION B]: TransactSaving(Alice, -60), runs to completion
USE ssi_demo;
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1 FOR UPDATE;             -- EXPECT: 70.00
UPDATE savings SET bal = bal - 60 WHERE custid = 1;              -- EXPECT: 1 row affected
COMMIT;
-- EXPECT: no wait (under RR, A's plain SELECT on savings took no lock).

-- C1 [SESSION C]: Balance(Alice), read only
USE ssi_demo;
SELECT CONNECTION_ID() AS session_C;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION READ ONLY;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 10.00
SELECT bal FROM checking WHERE custid = 1;                       -- EXPECT: 80.00
COMMIT;
-- Bal reports 10 + 80 = 90 < 100. No wait: nonlocking snapshot reads.

-- A2 [SESSION A]: WriteCheck finishes with the decision taken in A1
UPDATE checking SET bal = bal - 100 WHERE custid = 1;            -- EXPECT: 1 row affected
COMMIT;

-- A3 [ANY SESSION]: run the CHECK query from SECTION 00R.
-- EXPECT: 10.00 | -20.00 | -10.00
-- -> NO penalty, although Bal (committed BEFORE WC) showed 90.
--    NON-SERIALIZABLE, same as PostgreSQL SSI04 Section A.

-- ===== SECTION B: SERIALIZABLE (LOCKING READS)  [RUN 00R FIRST] ===========
-- A4 [SESSION A]: WriteCheck(Alice, 100)
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 70.00 (S lock)
SELECT bal FROM checking WHERE custid = 1 FOR UPDATE;            -- EXPECT: 80.00 (X lock)
-- A decides: no penalty. PAUSE A. Go to B2.

-- B2 [SESSION B]: TransactSaving(Alice, -60)
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1 FOR UPDATE;
-- EXPECT: THIS SELECT HANGS ("Running..."): it needs X on the savings row,
--   A holds S on it. Leave it waiting. Go to C2.

-- C2 [SESSION C]: Balance(Alice), READ ONLY
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION READ ONLY;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;
-- EXPECT: THIS SELECT HANGS TOO: under SERIALIZABLE it is a locking read
--   (S), even in a READ ONLY transaction, and it queues behind B's waiting X
--   request on the same row. Leave it waiting. Go back to A5.

-- A5 [SESSION A]: WriteCheck finishes
UPDATE checking SET bal = bal - 100 WHERE custid = 1;            -- EXPECT: 1 row affected
COMMIT;
-- EXPECT: as soon as A commits, B's SELECT (B2) returns 70.00.

-- B3 [SESSION B]: TransactSaving continues
UPDATE savings SET bal = bal - 60 WHERE custid = 1;              -- EXPECT: 1 row affected
COMMIT;
-- EXPECT: as soon as B commits, C's SELECT (C2) returns 10.00.

-- C3 [SESSION C]: Balance continues
SELECT bal FROM checking WHERE custid = 1;                       -- EXPECT: -20.00
COMMIT;
-- Bal shows 10 + (-20) = -10: consistent with what really happened.

-- B4 [ANY SESSION]: CHECK query. EXPECT: 10.00 | -20.00 | -10.00
-- = serial order WC, TS, Bal. Nobody was aborted; the locks forced B and C
--   to wait until A finished.
-- COMPARE with PostgreSQL SSI04 Section B: there B and C never waited,
-- and the conflict surfaced as 40001 in A (the pivot), which then retried.

-- ============================================================================
-- SSI04 | SMALLBANK: BALANCE -> WRITECHECK -> TRANSACTSAVING | PostgreSQL 18 (pgAdmin 4)
-- Verified step by step on PostgreSQL 18.7 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:5433, user postgres, database ssi_demo
--   (started with sibench/tmpfs_db.sh start pg). Any PostgreSQL 13+ works.
-- Sources: Cahill (2009) PhD thesis, Sections 2.8.2-2.8.4 (SmallBank, its
--          dangerous structure Bal -> WC -> TS -> Bal, WC is the pivot);
--          Fekete, O'Neil, O'Neil (2004) "A read-only transaction anomaly
--          under snapshot isolation" (the same three-transaction pattern).
-- Automated equivalent (full benchmark): smallbank.py run pg-si pg-ssi
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then F5 / Execute).
-- THREE-session lab: THREE DISTINCT CONNECTIONS (Session A, B and C):
--   pgAdmin -> open Query Tool three times on the same database (three tabs).
--   Verify with pg_backend_pid(): the three numbers MUST differ.
-- Keep the Query Tool "Auto commit" ON: an explicit BEGIN still opens a
-- transaction that stays open until COMMIT / ROLLBACK.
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
-- Non-serializable outcome (SI): Bal showed 90 (so the bank told Alice that
--   a $100 check would bounce) AND the final state has NO penalty
--   (checking = -20). Bal must come after TS (it saw savings = 10) and before
--   WC (it did not see WC's write), but WC did not see TS -> cycle
--   WC -rw-> TS -wr-> Bal -rw-> WC.  Without Bal, WC + TS alone are
--   serializable (order WC, TS): the read-only Bal is what makes it an anomaly.
-- Sections: 00 -> 00R -> A (REPEATABLE READ = SI) -> 00R -> B (SERIALIZABLE).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
SELECT version();
SHOW default_transaction_isolation;   -- EXPECT: read committed

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
DROP TABLE IF EXISTS account, savings, checking;
CREATE TABLE account (name VARCHAR(64) PRIMARY KEY, custid INT NOT NULL UNIQUE);
CREATE TABLE savings (custid INT PRIMARY KEY, bal NUMERIC(15,2) NOT NULL);
CREATE TABLE checking (custid INT PRIMARY KEY, bal NUMERIC(15,2) NOT NULL);
INSERT INTO account VALUES ('Alice', 1);
INSERT INTO savings VALUES (1, 70.00);
INSERT INTO checking VALUES (1, 80.00);
-- CHECK query, used at the end of each section:
SELECT s.bal AS savings, c.bal AS checking, s.bal + c.bal AS total
FROM savings s JOIN checking c USING (custid) WHERE custid = 1;
-- EXPECT now: 70.00 | 80.00 | 150.00

-- ========== SECTION A: ANOMALY UNDER REPEATABLE READ (= SI) ===============
-- A1 [SESSION A]: WriteCheck(Alice, 100) starts and reads
SELECT pg_backend_pid() AS session_A;
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 70.00
SELECT bal FROM checking WHERE custid = 1 FOR UPDATE;            -- EXPECT: 80.00
-- 70 + 80 = 150 >= 100 -> A decides: NO penalty, checking -= 100.
-- PAUSE A. Go to B1.

-- B1 [SESSION B]: TransactSaving(Alice, -60), runs to completion
SELECT pg_backend_pid() AS session_B;
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1 FOR UPDATE;             -- EXPECT: 70.00
-- 70 - 60 = 10 >= 0 -> allowed
UPDATE savings SET bal = bal - 60 WHERE custid = 1;              -- EXPECT: UPDATE 1
COMMIT;
-- EXPECT: no wait (A locked only the checking row).

-- C1 [SESSION C]: Balance(Alice), read only
SELECT pg_backend_pid() AS session_C;
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 10.00
SELECT bal FROM checking WHERE custid = 1;                       -- EXPECT: 80.00
COMMIT;
-- Bal reports 10 + 80 = 90 < 100: "a $100 check will be charged a penalty".

-- A2 [SESSION A]: WriteCheck finishes with the decision taken in A1
UPDATE checking SET bal = bal - 100 WHERE custid = 1;            -- EXPECT: UPDATE 1
COMMIT;                                                          -- EXPECT: success

-- A3 [ANY SESSION]: run the CHECK query from SECTION 00R.
-- EXPECT: 10.00 | -20.00 | -10.00
-- -> NO penalty was charged, although Bal (committed BEFORE WC) showed 90.
--    Matches neither serial order: NON-SERIALIZABLE (read-only anomaly).

-- ===== SECTION B: SERIALIZABLE (SSI)  [RUN 00R FIRST] =====================
-- A4 [SESSION A]: WriteCheck(Alice, 100)
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT custid FROM account WHERE name = 'Alice';                 -- EXPECT: 1
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 70.00
SELECT bal FROM checking WHERE custid = 1 FOR UPDATE;            -- EXPECT: 80.00
-- A decides: no penalty. PAUSE A. Go to B2.

-- B2 [SESSION B]: TransactSaving(Alice, -60)
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT custid FROM account WHERE name = 'Alice';
SELECT bal FROM savings WHERE custid = 1 FOR UPDATE;             -- EXPECT: 70.00
UPDATE savings SET bal = bal - 60 WHERE custid = 1;              -- EXPECT: UPDATE 1
COMMIT;
-- EXPECT: success, no wait. SSI records the rw-conflict A -> B
--   (A read savings, B wrote it), but one edge alone is harmless.

-- C2 [SESSION C]: Balance(Alice), READ ONLY
BEGIN ISOLATION LEVEL SERIALIZABLE READ ONLY;
SELECT custid FROM account WHERE name = 'Alice';
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 10.00
SELECT bal FROM checking WHERE custid = 1;                       -- EXPECT: 80.00
COMMIT;                                                          -- EXPECT: success
-- Bal again shows 90. Nothing is wrong YET: if A gave up now, the history
-- would be TS, Bal (serializable).

-- A5 [SESSION A]:
UPDATE checking SET bal = bal - 100 WHERE custid = 1;
-- EXPECT (immediately):
--   ERROR:  could not serialize access due to read/write dependencies
--           among transactions
--   SQLSTATE 40001
--   DETAIL:  Reason code: Canceled on identification as a pivot, during write.
--   HINT:  The transaction might succeed if retried.
-- A writes the checking row that C read -> edge C -> A. With A -> B and B
-- committed before C's snapshot, A is a pivot whose neighbours have both
-- committed: A is the only one that can still be aborted.
ROLLBACK;

-- A6 [SESSION A]: RETRY THE WHOLE WriteCheck
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT bal FROM savings WHERE custid = 1;                        -- EXPECT: 10.00
SELECT bal FROM checking WHERE custid = 1 FOR UPDATE;            -- EXPECT: 80.00
-- 10 + 80 = 90 < 100 -> PENALTY: checking -= 101
UPDATE checking SET bal = bal - 101 WHERE custid = 1;
COMMIT;

-- A7 [ANY SESSION]: CHECK query. EXPECT: 10.00 | -21.00 | -11.00
-- = serial order TS, Bal, WC: what Bal told Alice (penalty) really happened.
-- COMPARE with MySQL SSI04 Section B: there B and C never get to run
-- concurrently with A at all; they WAIT for A's locks.

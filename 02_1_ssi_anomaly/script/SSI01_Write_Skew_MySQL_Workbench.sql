-- ============================================================================
-- SSI01 | WRITE SKEW "ON-CALL DOCTORS" | MySQL 8.4+ / InnoDB (MySQL Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, empty password
--   (started with sibench/tmpfs_db.sh start my).
-- Source: Ports & Grittner (2012), Section 2.1.1, Figure 1.
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter / lightning icon).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   Workbench Home -> click the same connection tile TWICE (two connection
--   tabs). Verify with CONNECTION_ID(): the two numbers MUST differ.
-- Optional Session C (third connection) is an observer for lock tables.
-- Isolation level and autocommit are set PER SESSION by the SQL below; check
-- them with: SELECT @@transaction_isolation, @@autocommit;
-- While a statement waits for a lock, that Workbench tab shows "Running...".
--
-- Business rule: at least ONE doctor must stay on call.
-- Transaction logic: count doctors on call; if count >= 2, take MY doctor off.
-- Sections: 00 -> 00R -> A (RR) -> 00R -> B (SERIALIZABLE, autocommit=0)
--           -> 00R -> C (SERIALIZABLE, autocommit=1) -> 00R -> D (reader vs writer).
-- Automated equivalent: write_skew.py configs my-rr, my-ser, my-ser-ac1.
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
CREATE DATABASE IF NOT EXISTS ssi_demo;
USE ssi_demo;
SELECT VERSION() AS mysql_version;
SHOW VARIABLES LIKE 'innodb_lock_wait_timeout';     -- default 50 (seconds)
SHOW VARIABLES LIKE 'innodb_deadlock_detect';       -- EXPECT: ON

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
USE ssi_demo;
DROP TABLE IF EXISTS doctors;
CREATE TABLE doctors (
  name    VARCHAR(20) PRIMARY KEY,
  on_call BOOLEAN NOT NULL
) ENGINE=InnoDB;
INSERT INTO doctors VALUES ('Alice', TRUE), ('Bob', TRUE);
SELECT * FROM doctors ORDER BY name;   -- EXPECT: Alice 1, Bob 1

-- ========== SECTION A: WRITE SKEW UNDER REPEATABLE READ ====================
-- A1 [SESSION A]:
USE ssi_demo;
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
SET autocommit = 0;
SELECT COUNT(*) AS A_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- PAUSE A. Go to B1 in Session B.

-- B1 [SESSION B]:
USE ssi_demo;
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
SET autocommit = 0;
SELECT COUNT(*) AS B_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- PAUSE B. Go back to A2.

-- A2 [SESSION A]:  (A saw 2 >= 2, so Alice may go off call)
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
-- EXPECT: returns immediately. Go to B2.

-- B2 [SESSION B]:  (B also saw 2 >= 2, so Bob may go off call)
UPDATE doctors SET on_call = FALSE WHERE name = 'Bob';
-- EXPECT: returns immediately (plain SELECT under RR took no row locks).
-- Go back to A3.

-- A3 [SESSION A]:
COMMIT;
-- Go to B3.

-- B3 [SESSION B]:
COMMIT;

-- A4 [ANY SESSION]: CHECK
SELECT * FROM doctors ORDER BY name;
SELECT COUNT(*) AS on_call_after FROM doctors WHERE on_call = TRUE;
-- EXPECT: Alice 0, Bob 0 -> on_call_after = 0. RULE VIOLATED (write skew).

-- === SECTION B: SERIALIZABLE, autocommit=0 (LOCKING)  [RUN 00R FIRST] =======
-- A5 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
SELECT @@transaction_isolation, @@autocommit;   -- EXPECT: SERIALIZABLE, 0
SELECT COUNT(*) AS A_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- Plain SELECT is executed as SELECT ... FOR SHARE (MySQL 8.4 Manual 17.7.2.1).
-- PAUSE A. Go to B4.

-- B4 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
SELECT @@transaction_isolation, @@autocommit;   -- EXPECT: SERIALIZABLE, 0
SELECT COUNT(*) AS B_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- PAUSE B. Optional: run C1, then back to A6.

-- C1 [SESSION C, optional observer]: shared locks held by A and B
SELECT THREAD_ID, OBJECT_NAME, INDEX_NAME, LOCK_TYPE, LOCK_MODE,
       LOCK_STATUS, LOCK_DATA
FROM performance_schema.data_locks
WHERE OBJECT_SCHEMA = 'ssi_demo'
ORDER BY THREAD_ID, LOCK_TYPE, LOCK_DATA;
-- EXPECT for EACH of A and B: TABLE lock IS, and RECORD locks mode S
--   (next-key) on PRIMARY for 'Alice', 'Bob' and 'supremum pseudo-record'.
--   All GRANTED: shared locks are compatible with each other.

-- A6 [SESSION A]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
-- EXPECT: THIS STATEMENT HANGS ("Running..."): it needs an X lock on 'Alice'
--         but B holds an S lock on it. Do NOT wait for it. Optional: run C2.
-- Go to B5 in Session B.

-- C2 [SESSION C, optional observer]: who waits for whom?
SELECT waiting_pid, waiting_query, blocking_pid, blocking_query,
       wait_age, locked_index, locked_type
FROM sys.innodb_lock_waits;
-- EXPECT: waiting_pid = session_A, blocking_pid = session_B.

-- B5 [SESSION B]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Bob';
-- B needs an X lock on 'Bob' but A holds an S lock on it -> wait cycle.
-- EXPECT (immediately, in ONE of the two sessions, usually B):
--   Error Code: 1213. Deadlock found when trying to get lock;
--   try restarting transaction
-- InnoDB already rolled back the victim. The OTHER session's UPDATE completes.
-- IMPORTANT: in the victim session execute ROLLBACK next (harmless).
ROLLBACK;
-- Go back to A7 (if the victim was A, swap the roles of A and B below).

-- A7 [SESSION A]:
COMMIT;
-- EXPECT: success; Alice is now off call.

-- C3 [SESSION C, optional]: evidence for the report
SHOW ENGINE INNODB STATUS;
-- Look at section "LATEST DETECTED DEADLOCK": two transactions, each
-- HOLDS lock mode S and WAITS FOR lock_mode X on the other's row.

-- B6 [SESSION B]: RETRY THE WHOLE TRANSACTION
SELECT COUNT(*) AS B_on_call_retry FROM doctors WHERE on_call = TRUE;  -- EXPECT: 1
-- 1 < 2 -> application logic does NOT take Bob off call.
COMMIT;

-- A8 [ANY SESSION]: CHECK
SELECT * FROM doctors ORDER BY name;
SELECT COUNT(*) AS on_call_after FROM doctors WHERE on_call = TRUE;
-- EXPECT: on_call_after = 1. RULE PRESERVED.
-- COMPARE with PostgreSQL SSI01 Section B: same outcome, but here A WAITED
-- for a lock and the conflict surfaced as a DEADLOCK (1213) instead of a
-- serialization failure (40001) at COMMIT.

-- == SECTION C: SERIALIZABLE, autocommit=1 (EACH STATEMENT IS ITS OWN TXN) ===
-- [RUN 00R FIRST]
-- A9 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 1;
SELECT COUNT(*) AS A_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- This SELECT is a complete read-only transaction: nonlocking snapshot read.
-- Go to B7.

-- B7 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 1;
SELECT COUNT(*) AS B_on_call FROM doctors WHERE on_call = TRUE;   -- EXPECT: 2
-- Go back to A10.

-- A10 [SESSION A]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';   -- auto-committed
-- Go to B8.

-- B8 [SESSION B]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Bob';     -- auto-committed

-- A11 [ANY SESSION]: CHECK
SELECT COUNT(*) AS on_call_after FROM doctors WHERE on_call = TRUE;
-- EXPECT: 0. RULE VIOLATED although the level is SERIALIZABLE:
-- the read and the dependent write were two separate transactions.
-- LESSON: autocommit=1 nonlocking reads are only safe when the WHOLE
--         business operation is one SQL statement.

-- ===== SECTION D: DOES A READER BLOCK A WRITER?  [RUN 00R FIRST] ============
-- D-1: explicit READ ONLY transaction under SERIALIZABLE
-- A12 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION READ ONLY;
SELECT on_call AS A_alice FROM doctors WHERE name = 'Alice';   -- EXPECT: 1
-- HOLD TRANSACTION OPEN. Go to B9.

-- B9 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 1;
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
-- EXPECT: HANGS. READ ONLY does not stop the implicit FOR SHARE lock.
-- Optional: run C2 again (waiting_pid = session_B, blocking_pid = session_A).
-- Go back to A13.

-- A13 [SESSION A]:
COMMIT;
-- EXPECT: B9 completes right after this COMMIT.
-- COMPARE with PostgreSQL SSI01 Section C: there B never waited.

-- D-2: standalone SELECT with autocommit=1 (nonlocking consistent read)
-- B10 [SESSION B]: hold an uncommitted write
START TRANSACTION;
UPDATE doctors SET on_call = TRUE WHERE name = 'Alice';
-- HOLD TRANSACTION OPEN. Go to A14.

-- A14 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 1;
SELECT on_call AS A_alice FROM doctors WHERE name = 'Alice';
-- EXPECT: returns IMMEDIATELY with 0 (last committed version, read from
--         undo log). The same SELECT inside START TRANSACTION would wait.
-- Go to B11.

-- B11 [SESSION B]:
ROLLBACK;

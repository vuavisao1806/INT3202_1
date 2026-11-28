-- ============================================================================
-- SSI02 | SIBENCH STEP BY STEP | PostgreSQL 18 (pgAdmin 4 Query Tool)
-- Source: Ports & Grittner (2012), Section 8.1. Automated: sibench.py pg-si pg-ssi
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then press F5 / "Execute script").
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   pgAdmin: right-click database ssi_demo -> Query Tool, twice.
--   Verify with pg_backend_pid(): the two numbers MUST differ.
-- Session C (third Query Tool) is the observer: it shows the SAME signal that
-- sibench.py samples to count lock waits (pg_stat_activity.wait_event_type).
-- Keep "Auto commit" ON: an explicit BEGIN keeps the transaction open.
--
-- The two SIBench transactions (each request = ONE transaction):
--   Q: SELECT k FROM sibench ORDER BY v, k LIMIT 1      -- full table scan
--   U: UPDATE sibench SET v = v + 1 WHERE k = :k         -- one random key
-- In the benchmark Q and U commit immediately; here we HOLD them open so
-- that the overlap of two concurrent workers becomes visible.
-- Sections: 00 -> 00R -> A -> 00R -> B -> 00R -> C.
-- Each of A, B, C is run twice: once with REPEATABLE READ (pg-si) and once
-- with SERIALIZABLE (pg-ssi): replace <ISO> in BEGIN ISOLATION LEVEL <ISO>.
-- ============================================================================

-- ====================== SECTION 00: SETUP + PLAN CHECK =====================
SELECT version();
DROP TABLE IF EXISTS sibench;
CREATE TABLE sibench (k INT PRIMARY KEY, v INT NOT NULL);
INSERT INTO sibench SELECT g, 0 FROM generate_series(0, 9) g;   -- N = 10
VACUUM ANALYZE sibench;
EXPLAIN SELECT k FROM sibench ORDER BY v, k LIMIT 1;
-- EXPECT: "Seq Scan on sibench" under Limit/Sort -> Q really scans the table.
-- (sibench.py prints a warning if this is not the case.)

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
UPDATE sibench SET v = 0;
SELECT k, v FROM sibench ORDER BY k;   -- EXPECT: 10 rows, v = 0

-- ======== SECTION A: DOES AN UNCOMMITTED U BLOCK A Q?  (writer vs reader) ====
-- A1 [SESSION A]: worker 1 is in the middle of U on key 3
SELECT pg_backend_pid() AS session_A;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- or REPEATABLE READ
UPDATE sibench SET v = v + 1 WHERE k = 3;
-- HOLD TRANSACTION OPEN. Go to B1.

-- B1 [SESSION B]: worker 2 runs Q at the same time
SELECT pg_backend_pid() AS session_B;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- same level as A1
SELECT k FROM sibench ORDER BY v, k LIMIT 1;
COMMIT;
-- EXPECT: returns IMMEDIATELY with k = 0 (reads the committed version of
--         key 3, v = 0, from its snapshot). Go back to A2.

-- A2 [SESSION A]:
COMMIT;
-- RESULT: under both SI and SSI a writer never blocks Q.

-- === SECTION B: DOES AN OPEN Q BLOCK A U?  (reader vs writer) [RUN 00R] =====
-- A3 [SESSION A]: worker 1 is in the middle of Q (scan finished, not committed)
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- or REPEATABLE READ
SELECT k FROM sibench ORDER BY v, k LIMIT 1;   -- EXPECT: 0
-- HOLD TRANSACTION OPEN. Optional: run C1. Go to B2.

-- C1 [SESSION C, observer]: what did Q leave behind?
SELECT pid, locktype, relation::regclass AS rel, mode, granted
FROM pg_locks
WHERE relation = 'sibench'::regclass
ORDER BY pid, mode;
-- EXPECT under SERIALIZABLE: AccessShareLock (normal table-access lock)
--   AND SIReadLock (locktype relation) for session_A.
-- EXPECT under REPEATABLE READ: only AccessShareLock, no SIReadLock.
-- Neither of them conflicts with an UPDATE's row lock.

-- B2 [SESSION B]: worker 2 runs U on a key that Q has just read
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- same level as A3
UPDATE sibench SET v = v + 1 WHERE k = 0;
COMMIT;
-- EXPECT: UPDATE and COMMIT return IMMEDIATELY although A is still open.
-- Go back to A4.

-- A4 [SESSION A]:
SELECT k FROM sibench ORDER BY v, k LIMIT 1;   -- EXPECT: 0 (same snapshot)
COMMIT;
SELECT k FROM sibench ORDER BY v, k LIMIT 1;   -- EXPECT: 1 (key 0 now has v = 1)
-- RESULT: Q never blocks U. Equivalent serial order: Q -> U.
-- Compare with MySQL SSI02 Section B (autocommit=0): there U WAITS.

-- == SECTION C: TWO U ON THE SAME KEY (ww-conflict)  [RUN 00R FIRST] ========
-- This is the source of the "pg_40001_concurrent_update" retries and of the
-- lock waits that sibench.py reports for PostgreSQL.
-- A5 [SESSION A]: worker 1 updates key 5, not committed yet
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- or REPEATABLE READ
UPDATE sibench SET v = v + 1 WHERE k = 5;
-- HOLD TRANSACTION OPEN. Go to B3.

-- B3 [SESSION B]: worker 2 picks the same key
BEGIN ISOLATION LEVEL SERIALIZABLE;            -- same level as A5
UPDATE sibench SET v = v + 1 WHERE k = 5;
-- EXPECT: THIS STATEMENT HANGS (waits for A's row lock). Go to C2.

-- C2 [SESSION C, observer]: the signal sibench.py samples every 10 ms
SELECT pid, state, wait_event_type, wait_event, LEFT(query, 50) AS query
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid();
-- EXPECT: session_B has wait_event_type = 'Lock', wait_event = 'transactionid'
--         -> sibench.py counts this as ONE lock wait.
-- Go back to A6.

-- A6 [SESSION A]:
COMMIT;
-- EXPECT in Session B, right after this COMMIT:
--   ERROR: could not serialize access due to concurrent update
--   SQLSTATE 40001        (same under REPEATABLE READ and SERIALIZABLE)
-- This is first-updater-wins: B's snapshot does not contain A's update.

-- B4 [SESSION B]: the transaction is aborted -> ROLLBACK, then RETRY it
ROLLBACK;
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE sibench SET v = v + 1 WHERE k = 5;
COMMIT;
-- EXPECT: success now (new snapshot sees A's commit).

-- C3 [ANY SESSION]: CHECK
SELECT v FROM sibench WHERE k = 5;   -- EXPECT: 2 (both increments applied)
-- In sibench.py this request counts as: 1 committed, 1 aborted attempt
-- (pg_40001_concurrent_update), requests_retried += 1, and its latency
-- includes the wait + the retry.

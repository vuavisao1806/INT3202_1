-- ============================================================================
-- SSI06 | WHY SIBENCH ABORTS SO MUCH ON SMALL TABLES: SEQ SCAN -> SIReadLock
--         ON THE WHOLE TABLE | PostgreSQL 18 (pgAdmin 4 Query Tool)
-- Verified step by step on PostgreSQL 18.7 (tmpfs instance).
-- Connection used by the lab: 127.0.0.1:5433, user postgres, database ssi_demo.
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then F5 / "Execute script").
--            For EXPLAIN use F5 as well (text plan in Data Output, column
--            "QUERY PLAN"), not the graphical Explain button.
-- Three connections: Session A and Session B (the two workers) and Session C
--   (observer). pgAdmin: right-click database ssi_demo -> Query Tool, 3 times.
--   Verify with pg_backend_pid(): the numbers MUST differ.
-- Keep "Auto commit" ON: an explicit BEGIN keeps the transaction open.
--
-- Background (SIBench result, pg-ssi, 16 workers): aborts "read/write
--   dependencies" = 1,125,725 at N = 10 and 415,913 at N = 100, but only 27
--   at N = 1000. The drop is not gradual: it is a cliff between 100 and 1000.
-- Explanation shown here:
--   * The table has an index (PRIMARY KEY), but for N <= 100 the planner
--     prefers a Seq Scan for  UPDATE ... WHERE k = ?  (cheaper on 1-2 pages).
--   * A Seq Scan under SERIALIZABLE takes an SIReadLock on the WHOLE TABLE:
--     SSI then believes the UPDATE "read" every row.
--   * Two UPDATEs on DIFFERENT keys therefore look like a read/write cycle
--     and one of them is aborted (false positive).
--   * For N >= 1000 the planner uses an Index Scan: the SIReadLock covers
--     only one index page, and two UPDATEs on different keys both commit.
-- Two tables with the SIBench schema: ssi06_small (N = 100), ssi06_big (N = 1000).
-- Sections: 00 -> A -> B -> 00R -> C -> 00R -> D -> 00R -> E -> 99.
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
SELECT version();
DROP TABLE IF EXISTS ssi06_small, ssi06_big;
CREATE TABLE ssi06_small (k INT PRIMARY KEY, v INT NOT NULL);   -- PRIMARY KEY
CREATE TABLE ssi06_big   (k INT PRIMARY KEY, v INT NOT NULL);   -- = B-tree index
INSERT INTO ssi06_small SELECT g, 0 FROM generate_series(0, 99)  g;   -- N = 100
INSERT INTO ssi06_big   SELECT g, 0 FROM generate_series(0, 999) g;   -- N = 1000
VACUUM ANALYZE ssi06_small;
VACUUM ANALYZE ssi06_big;
-- Both tables really have an index:
SELECT tablename, indexname FROM pg_indexes WHERE tablename LIKE 'ssi06_%';
-- EXPECT: ssi06_big | ssi06_big_pkey   and   ssi06_small | ssi06_small_pkey

-- ============ SECTION 00R: RESET (ONE SESSION; before C, D, E) ==============
UPDATE ssi06_small SET v = 0;
UPDATE ssi06_big   SET v = 0;

-- ================ SECTION A: SAME QUERY, TWO DIFFERENT PLANS ================
-- A1 [ANY SESSION]: N = 100
EXPLAIN UPDATE ssi06_small SET v = v + 1 WHERE k = 5;
-- EXPECT:  Update on ssi06_small  (cost=0.00..2.25 ...)
--            ->  Seq Scan on ssi06_small  (cost=0.00..2.25 ...)
--                  Filter: (k = 5)
-- A2 [ANY SESSION]: N = 1000
EXPLAIN UPDATE ssi06_big SET v = v + 1 WHERE k = 5;
-- EXPECT:  Update on ssi06_big  (cost=0.28..8.29 ...)
--            ->  Index Scan using ssi06_big_pkey on ssi06_big  (cost=0.28..8.29 ...)
--                  Index Cond: (k = 5)
-- Seq Scan cost grows with the table (2.25 for 100 rows); Index Scan cost is
-- almost constant (~8.3). The planner picks the cheaper one, so the switch
-- happens somewhere between 100 and 1000 rows.

-- ============ SECTION B: WHAT DOES SSI RECORD AS "READ"? (SIReadLock) =======
-- B1 [SESSION A]: one SIBench U on the small table, kept open
SELECT pg_backend_pid() AS session_A;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 1;
-- HOLD TRANSACTION OPEN. Go to B2.

-- B2 [SESSION C, observer]:
SELECT pid, locktype, relation::regclass AS rel, page, tuple, mode
FROM pg_locks
WHERE mode = 'SIReadLock'
ORDER BY pid, locktype;
-- EXPECT: one row:  <session_A> | relation | ssi06_small | NULL | NULL | SIReadLock
--   -> SSI considers that A read EVERY row of ssi06_small.

-- B3 [SESSION A]:
ROLLBACK;

-- B4 [SESSION A]: the same U on the big table
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_big SET v = v + 1 WHERE k = 1;
-- HOLD TRANSACTION OPEN. Run B2 again in SESSION C.
-- EXPECT: one row:  <session_A> | page | ssi06_big_pkey | 1 | NULL | SIReadLock
--   -> only the index page that the Index Scan walked through is recorded.

-- B5 [SESSION A]:
ROLLBACK;

-- ===== SECTION C: TWO U ON DIFFERENT KEYS, SMALL TABLE  [RUN 00R FIRST] =====
-- C1 [SESSION A]: worker 1 updates key 1
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 1;            -- EXPECT: UPDATE 1
-- HOLD TRANSACTION OPEN. Go to C2.

-- C2 [SESSION B]: worker 2 updates key 2 (a DIFFERENT key)
SELECT pg_backend_pid() AS session_B;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 2;            -- EXPECT: UPDATE 1, no wait
-- HOLD TRANSACTION OPEN. Go to C3.

-- C3 [SESSION A]:
COMMIT;                                                   -- EXPECT: success

-- C4 [SESSION B]:
COMMIT;
-- EXPECT:
--   ERROR:  could not serialize access due to read/write dependencies
--           among transactions
--   DETAIL: Reason code: Canceled on identification as a pivot, during
--           commit attempt.
--   SQLSTATE 40001
-- Why: A "read" the whole table (incl. key 2, written by B) -> A -rw-> B;
--      B "read" the whole table (incl. key 1, written by A) -> B -rw-> A.
--      A cycle of rw edges, A already committed -> B is aborted.
-- In reality the two UPDATEs touch different rows and any order would give
-- the same result: this abort is a FALSE POSITIVE caused by the coarse lock.

-- C5 [SESSION B]: retry, as sibench.py does
ROLLBACK;
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 2;
COMMIT;                                                   -- EXPECT: success

-- C6 [ANY SESSION]: CHECK
SELECT k, v FROM ssi06_small WHERE k IN (1, 2) ORDER BY k;
-- EXPECT: 1 | 1   and   2 | 1   (correct, but B needed 2 attempts)

-- ====== SECTION D: SAME SCHEDULE, BIG TABLE (Index Scan)  [RUN 00R FIRST] ===
-- D1 [SESSION A]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_big SET v = v + 1 WHERE k = 1;              -- EXPECT: UPDATE 1
-- D2 [SESSION B]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_big SET v = v + 1 WHERE k = 2;              -- EXPECT: UPDATE 1, no wait
-- D3 [SESSION A]:
COMMIT;                                                   -- EXPECT: success
-- D4 [SESSION B]:
COMMIT;                                                   -- EXPECT: success (no 40001)
-- D5 [ANY SESSION]: CHECK
SELECT k, v FROM ssi06_big WHERE k IN (1, 2) ORDER BY k;
-- EXPECT: 1 | 1   and   2 | 1   -> both committed at the first attempt.

-- ==== SECTION E: SMALL TABLE WITH enable_seqscan = off  [RUN 00R FIRST] =====
-- The setting dbt2pp.py and ticket.py use (sibench.py does NOT, on purpose:
-- it keeps the default planner, which is why the effect shows in SIBench).
-- E1 [SESSION A]:
SET enable_seqscan = off;
EXPLAIN UPDATE ssi06_small SET v = v + 1 WHERE k = 5;
-- EXPECT: Index Scan using ssi06_small_pkey on ssi06_small
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 1;
-- Optional: run B2 in SESSION C -> EXPECT: page | ssi06_small_pkey | 1
-- E2 [SESSION B]:
SET enable_seqscan = off;
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE ssi06_small SET v = v + 1 WHERE k = 2;            -- EXPECT: UPDATE 1, no wait
-- E3 [SESSION A]:
COMMIT;                                                   -- EXPECT: success
-- E4 [SESSION B]:
COMMIT;                                                   -- EXPECT: success (no 40001)
-- E5 [ANY SESSION]:
SELECT k, v FROM ssi06_small WHERE k IN (1, 2) ORDER BY k;   -- EXPECT: 1 | 1, 2 | 1
-- E6 [SESSION A and SESSION B]:
RESET enable_seqscan;
-- RESULT: same small table, same schedule as Section C, no abort: the cause
-- of C4 is the Seq Scan plan, not the table size itself.

-- ====================== SECTION 99: CLEANUP ================================
DROP TABLE IF EXISTS ssi06_small, ssi06_big;

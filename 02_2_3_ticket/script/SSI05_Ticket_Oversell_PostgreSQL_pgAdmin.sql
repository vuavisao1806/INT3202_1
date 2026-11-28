-- ============================================================================
-- SSI05 | TICKET SALE: TWO BUYERS, ONE TICKET LEFT | PostgreSQL 18 (pgAdmin 4)
-- Verified step by step on PostgreSQL 18.7 (tmpfs instance).
-- Connection used by the lab: 127.0.0.1:5433, user postgres, database ssi_demo
--   (started with sibench/tmpfs_db.sh start pg). Any PostgreSQL 13+ works.
-- Automated equivalent (full benchmark): ticket.py run pg-si pg-ssi
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then F5 / Execute).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   pgAdmin -> open Query Tool twice on the same database (two tabs).
--   Verify with pg_backend_pid(): the two numbers MUST differ.
-- Keep the Query Tool "Auto commit" ON: an explicit BEGIN still opens a
-- transaction that stays open until COMMIT / ROLLBACK.
--
-- Scenario: a concert sells ONE ticket class 'VIP' with quota = 60;
--   59 tickets are already sold. Buyers A and B both try to buy the last one.
-- Two ways to write "buy one ticket":
--   COUNT-INSERT : count the sold tickets; if count < quota, insert a ticket.
--   COUNTER      : UPDATE inventory SET remaining = remaining - 1
--                  WHERE remaining > 0; if 1 row changed, insert a ticket.
-- Correct result: exactly 60 tickets, the other buyer gets "SOLD OUT".
-- Why SI fails with COUNT-INSERT: A and B insert DIFFERENT new rows, so they
--   never write the same row and first-updater-wins never fires. What they
--   conflict on is the PREDICATE "tickets of type 1" (a phantom).
-- Sections: 00 -> 00R -> A (SI, oversell) -> 00R -> B (SSI)
--           -> 00R -> C (SI + FOR UPDATE: a trap) -> 00R -> D (SI, COUNTER).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
SELECT version();
SHOW default_transaction_isolation;   -- EXPECT: read committed

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
DROP TABLE IF EXISTS ticket_sale, inventory, ticket_type;
CREATE TABLE ticket_type (type INT PRIMARY KEY, name VARCHAR(20), quota INT NOT NULL,
                          price NUMERIC(10,2) NOT NULL);
CREATE TABLE inventory (type INT PRIMARY KEY, remaining INT NOT NULL);
CREATE TABLE ticket_sale (request_id INT PRIMARY KEY, type INT NOT NULL, buyer VARCHAR(20));
CREATE INDEX ix_sale_type ON ticket_sale (type);
INSERT INTO ticket_type VALUES (1, 'VIP', 60, 500.00);
INSERT INTO inventory VALUES (1, 1);                      -- 60 - 59 = 1 left
INSERT INTO ticket_sale SELECT i, 1, 'earlier' FROM generate_series(1, 59) AS i;
-- CHECK query, used at the end of each section:
SELECT (SELECT COUNT(*) FROM ticket_sale WHERE type = 1) AS sold,
       (SELECT quota FROM ticket_type WHERE type = 1)     AS quota,
       (SELECT remaining FROM inventory WHERE type = 1)   AS remaining;
-- EXPECT now: 59 | 60 | 1

-- ===== SECTION A: COUNT-INSERT UNDER REPEATABLE READ (= SI) ===============
-- A1 [SESSION A]:
SELECT pg_backend_pid() AS session_A;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59 (< 60)
-- PAUSE A. Go to B1.

-- B1 [SESSION B]:
SELECT pg_backend_pid() AS session_B;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59 (< 60)
-- Go to A2.

-- A2 [SESSION A]:
INSERT INTO ticket_sale VALUES (100, 1, 'A');             -- EXPECT: INSERT 0 1
COMMIT;                                                   -- EXPECT: success

-- B2 [SESSION B]:
INSERT INTO ticket_sale VALUES (101, 1, 'B');             -- EXPECT: INSERT 0 1, no wait
COMMIT;                                                   -- EXPECT: success

-- B3 [ANY SESSION]: CHECK query. EXPECT: 61 | 60 | 1
-- -> 61 tickets sold for 60 seats: OVERSELL under SI.

-- ===== SECTION B: COUNT-INSERT UNDER SERIALIZABLE (SSI)  [RUN 00R FIRST] ===
-- A3 [SESSION A]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59
-- Go to B4.

-- B4 [SESSION B]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59
-- Go to A4.

-- A4 [SESSION A]:
INSERT INTO ticket_sale VALUES (100, 1, 'A');             -- EXPECT: INSERT 0 1
COMMIT;                                                   -- EXPECT: success

-- B5 [SESSION B]:
INSERT INTO ticket_sale VALUES (101, 1, 'B');
-- EXPECT (immediately, nothing ever waits):
--   ERROR:  could not serialize access due to read/write dependencies
--           among transactions
--   SQLSTATE 40001
-- SSI saw A -rw-> B (A counted the range B inserts into) and B -rw-> A
-- (B counted the range A inserted into), A already committed -> abort B.
ROLLBACK;

-- B6 [SESSION B]: RETRY THE WHOLE PURCHASE
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 60 -> SOLD OUT
COMMIT;

-- B7 [ANY SESSION]: CHECK query. EXPECT: 60 | 60 | 1

-- ===== SECTION C: SI + SELECT ... FOR UPDATE  (A TRAP)  [RUN 00R FIRST] ====
-- A common "fix" attempt: lock the ticket_type row first, so that buyers of
-- the same class queue up. It does NOT work under REPEATABLE READ.
-- A5 [SESSION A]:
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT quota FROM ticket_type WHERE type = 1 FOR UPDATE;  -- EXPECT: 60
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59
INSERT INTO ticket_sale VALUES (100, 1, 'A');
-- PAUSE A. Go to B8.

-- B8 [SESSION B]:
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT quota FROM ticket_type WHERE type = 1 FOR UPDATE;
-- EXPECT: THIS SELECT HANGS (A holds the row lock). B's SNAPSHOT WAS ALREADY
--   TAKEN when this statement started, i.e. BEFORE A commits. Go to A6.

-- A6 [SESSION A]:
COMMIT;
-- EXPECT: B's SELECT (B8) now returns 60. No error: A only LOCKED the
--   ticket_type row, it did not change it.

-- B9 [SESSION B]:
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;
-- EXPECT: 59 (!) -- B still reads its OLD snapshot, A's ticket is invisible.
INSERT INTO ticket_sale VALUES (101, 1, 'B');
COMMIT;                                                   -- EXPECT: success

-- B10 [ANY SESSION]: CHECK query. EXPECT: 61 | 60 | 1
-- -> STILL OVERSOLD although B waited. Waiting alone does not help under SI;
--    it works only in READ COMMITTED (a new snapshot for every statement) or
--    if the guard row is really UPDATEd (then B gets 40001, see Section D).

-- ===== SECTION D: COUNTER UNDER REPEATABLE READ (= SI)  [RUN 00R FIRST] ====
-- A7 [SESSION A]:
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT price FROM ticket_type WHERE type = 1;             -- EXPECT: 500.00 (preparation)
UPDATE inventory SET remaining = remaining - 1
WHERE type = 1 AND remaining > 0;                         -- EXPECT: UPDATE 1
INSERT INTO ticket_sale VALUES (100, 1, 'A');
-- PAUSE A. Go to B11.

-- B11 [SESSION B]:
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT price FROM ticket_type WHERE type = 1;             -- EXPECT: 500.00, no wait
UPDATE inventory SET remaining = remaining - 1
WHERE type = 1 AND remaining > 0;
-- EXPECT: THIS UPDATE HANGS (A holds the inventory row). Go to A8.

-- A8 [SESSION A]:
COMMIT;
-- EXPECT: as soon as A commits, B's UPDATE (B11) fails:
--   ERROR:  could not serialize access due to concurrent update
--   SQLSTATE 40001
-- A changed the row after B's snapshot (first-updater-wins). The same
-- happens under SERIALIZABLE.

-- B12 [SESSION B]: RETRY THE WHOLE PURCHASE (including the preparation)
ROLLBACK;
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT price FROM ticket_type WHERE type = 1;             -- EXPECT: 500.00 (done AGAIN)
UPDATE inventory SET remaining = remaining - 1
WHERE type = 1 AND remaining > 0;                         -- EXPECT: UPDATE 0 -> SOLD OUT
COMMIT;

-- B13 [ANY SESSION]: CHECK query. EXPECT: 60 | 60 | 0
-- Correct even under SI, but B waited AND aborted AND redid its preparation.
-- COMPARE with MySQL SSI05 Section C: there B waits and then simply sees
-- remaining = 0, without any error and without redoing anything.

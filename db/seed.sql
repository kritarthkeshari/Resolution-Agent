-- seed.sql — deterministic demo data for the Resolution Agent
-- Author: Kritarth Keshari
--
-- Exactly the rows that used to be hard-coded in tools.py, now as SQL. Each
-- order is rigged to exercise a different branch of the agent's decision tree:
--   ORD-1001  t-shirt,    eligible, in stock (7)  -> EXCHANGE path
--   ORD-1002  headphones, eligible, out of stock  -> REFUND path
--   ORD-1003  mug,        NOT eligible            -> REFUND path (ineligible)
--   ORD-1004  t-shirt,    eligible, in stock,     -> RETURN path (idempotency:
--             EXCHANGE ALREADY INITIATED             exchange already in flight,
--                                                    so re-asking yields a return)
--   ORD-9999  (absent)                            -> graceful "not found"
--
-- ON CONFLICT ... DO UPDATE makes this an "upsert": re-running the seed resets
-- the demo rows to these values instead of raising a duplicate-key error.

-- Reset the idempotency-related logs so re-seeding truly restores the known
-- demo state: after this, ONLY ORD-1004 has an exchange on record (inserted
-- below), so the exchange-path demo (ORD-1001) is a fresh exchange again and
-- the return/idempotency demo (ORD-1004) is reproducible. Orders are referenced
-- by these rows, so clear them before the upserts below.
DELETE FROM returns;
DELETE FROM exchanges;

INSERT INTO items (item_id, item_name, stock_count) VALUES
    ('ITM-TSHIRT',     'Cotton T-Shirt',      7),
    ('ITM-HEADPHONES', 'Wireless Headphones', 0),
    ('ITM-MUG',        'Ceramic Mug',         15)
ON CONFLICT (item_id) DO UPDATE
    SET item_name   = EXCLUDED.item_name,
        stock_count = EXCLUDED.stock_count;

INSERT INTO orders
    (order_id, customer_name, customer_email, item_id, amount, status, exchange_eligible) VALUES
    ('ORD-1001', 'Asha Mehta',  'asha.mehta@example.com',  'ITM-TSHIRT',     24.99, 'delivered', TRUE),
    ('ORD-1002', 'Liam Carter', 'liam.carter@example.com', 'ITM-HEADPHONES', 89.50, 'delivered', TRUE),
    ('ORD-1003', 'Priya Nair',  'priya.nair@example.com',  'ITM-MUG',        12.00, 'delivered', FALSE),
    ('ORD-1004', 'Noah Fischer', 'noah.fischer@example.com', 'ITM-TSHIRT',   24.99, 'delivered', TRUE)
ON CONFLICT (order_id) DO UPDATE
    SET customer_name     = EXCLUDED.customer_name,
        customer_email    = EXCLUDED.customer_email,
        item_id           = EXCLUDED.item_id,
        amount            = EXCLUDED.amount,
        status            = EXCLUDED.status,
        exchange_eligible = EXCLUDED.exchange_eligible;

-- ORD-1004 already has an exchange in flight. This seeded row is what makes the
-- idempotency path reproducible: lookup_order will report exchange_initiated =
-- true for ORD-1004, so a fresh "please exchange ORD-1004" must become a RETURN,
-- never a second exchange. ON CONFLICT DO NOTHING keeps re-seeding idempotent.
INSERT INTO exchanges (order_id, exchange_reference) VALUES
    ('ORD-1004', 'EXC-1004')
ON CONFLICT (order_id) DO NOTHING;

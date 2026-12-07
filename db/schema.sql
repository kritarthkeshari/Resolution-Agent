-- schema.sql — PostgreSQL schema for the Decision-Making Resolution Agent
-- Author: Kritarth Keshari
--
-- This replaces the in-memory Python dicts that used to live in tools.py
-- (_ORDERS and _INVENTORY) with real, persistent relational tables.
--
-- Design (normalized):
--   items          one row per product: its name and current warehouse stock.
--   orders         one row per order, pointing at an item by foreign key.
--   refunds        an append-only audit log — process_refund writes here.
--   notifications  an append-only log — notify_customer writes here.
--   exchanges      ONE row per order (UNIQUE) — initiate_exchange writes here.
--                  This table is the source of truth for idempotency: because
--                  order_id is UNIQUE, the database itself makes it impossible
--                  to initiate a second exchange for the same order.
--   returns        an append-only audit log — request_return writes here. When
--                  a customer asks to exchange an order that already has an
--                  exchange in flight, the agent requests a RETURN instead.
--
-- Every statement is idempotent (IF NOT EXISTS), so init_db.py can run this
-- as many times as you like without error.

-- ---------------------------------------------------------------------------
-- items: the product catalog + live stock level.
-- `available` is NOT stored — it is derived (stock_count > 0) in the query,
-- so stock and availability can never disagree.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS items (
    item_id     TEXT PRIMARY KEY,                 -- e.g. 'ITM-TSHIRT'
    item_name   TEXT        NOT NULL,             -- e.g. 'Cotton T-Shirt'
    stock_count INTEGER     NOT NULL DEFAULT 0
                CHECK (stock_count >= 0)
);

-- ---------------------------------------------------------------------------
-- orders: one customer order. Each references exactly one catalog item.
-- The REFERENCES clause makes it impossible to insert an order for an item
-- that does not exist — the database enforces referential integrity for us.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    order_id          TEXT PRIMARY KEY,           -- e.g. 'ORD-1001'
    customer_name     TEXT        NOT NULL,
    customer_email    TEXT        NOT NULL,
    item_id           TEXT        NOT NULL REFERENCES items (item_id),
    amount            NUMERIC(10, 2) NOT NULL,    -- money: exact, 2 decimals
    status            TEXT        NOT NULL DEFAULT 'delivered',
    exchange_eligible BOOLEAN     NOT NULL DEFAULT TRUE
);

-- ---------------------------------------------------------------------------
-- refunds: an audit trail. process_refund INSERTs one row per refund it issues.
-- Because the agent only refunds a verified order once per session, this is a
-- log, not a unique key — repeated demo runs simply append more rows.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS refunds (
    id               BIGSERIAL PRIMARY KEY,
    order_id         TEXT        NOT NULL REFERENCES orders (order_id),
    refund_reference TEXT        NOT NULL,
    amount_refunded  NUMERIC(10, 2) NOT NULL,
    reason           TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- notifications: an audit trail of the confirmation emails the agent "sends".
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notifications (
    id         BIGSERIAL PRIMARY KEY,
    email      TEXT        NOT NULL,
    message    TEXT        NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- exchanges: the idempotency table. initiate_exchange INSERTs one row per
-- order. order_id is UNIQUE, so a second exchange for the same order is
-- rejected by the database — exchanges are idempotent by construction. The
-- presence of a row here is what lookup_order reports as `exchange_initiated`.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS exchanges (
    id                 BIGSERIAL PRIMARY KEY,
    order_id           TEXT        NOT NULL UNIQUE REFERENCES orders (order_id),
    exchange_reference TEXT        NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- returns: an audit trail of return requests. request_return INSERTs one row
-- per return. This is the resolution the agent falls back to when a customer
-- asks to exchange an order whose exchange was already initiated.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS returns (
    id               BIGSERIAL PRIMARY KEY,
    order_id         TEXT        NOT NULL REFERENCES orders (order_id),
    return_reference TEXT        NOT NULL,
    reason           TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

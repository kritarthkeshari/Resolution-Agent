"""
tools.py — Phase 1 (now PostgreSQL-backed)

Decision-Making Resolution Agent
The agent's real-world actions, each a plain deterministic function that returns
STRUCTURED data (a dict with a "status" field of "success" or "error").

Author: Kritarth Keshari

WHAT CHANGED
------------
These four functions used to read and write two in-memory Python dicts
(_ORDERS and _INVENTORY). Those are gone. Each function now runs a real SQL
query against PostgreSQL through db.connect():

    lookup_order     SELECT an order (joined to its item for the name), plus a
                     derived exchange_initiated flag (EXISTS in exchanges)
    check_inventory  SELECT an item's stock level
    initiate_exchange INSERT a row into the exchanges table (idempotent)
    request_return   INSERT a row into the returns audit log
    process_refund   INSERT a row into the refunds audit log
    notify_customer  INSERT a row into the notifications audit log

The RETURN SHAPES are deliberately identical to before, so the agent loop,
guardrails, payload-pruning middleware, the TTL cache, and the React console
all keep working without any change. That is the whole point: we swapped the
data layer, not the contract.

ONE GOTCHA — Decimal vs float:
Postgres NUMERIC columns come back as Python Decimal, which json.dumps() cannot
serialize. The agent serializes every tool result to JSON, so we cast money
values to float() before returning them.
"""

from db import connect


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------
def lookup_order(order_id):
    """Look up a customer order by its id. Returns structured order details.

    `exchange_initiated` is DERIVED, never stored on the order row: it is true
    exactly when a row for this order exists in the exchanges table. This is the
    idempotency signal the agent must read before (re-)initiating an exchange —
    if an exchange is already in flight, the resolution is a return, not a
    second exchange.
    """
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT o.order_id,
                   o.customer_name,
                   o.customer_email,
                   o.item_id,
                   i.item_name,
                   o.amount,
                   o.status AS order_status,
                   o.exchange_eligible,
                   EXISTS (
                       SELECT 1 FROM exchanges e WHERE e.order_id = o.order_id
                   ) AS exchange_initiated
            FROM orders o
            JOIN items i ON i.item_id = o.item_id
            WHERE o.order_id = %s
            """,
            (order_id,),
        )
        order = cur.fetchone()

    if order is None:
        return {
            "status": "error",
            "error": "order_not_found",
            "message": f"No order found with id '{order_id}'.",
        }
    return {
        "status": "success",
        "order_id": order["order_id"],
        "customer_name": order["customer_name"],
        "customer_email": order["customer_email"],
        "item_id": order["item_id"],
        "item_name": order["item_name"],
        "amount": float(order["amount"]),  # Decimal -> float for JSON
        "order_status": order["order_status"],
        "exchange_eligible": order["exchange_eligible"],
        "exchange_initiated": order["exchange_initiated"],  # idempotency signal
    }


def check_inventory(item_id):
    """Check warehouse stock for an item id. Returns count and availability."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT item_id, stock_count FROM items WHERE item_id = %s",
            (item_id,),
        )
        item = cur.fetchone()

    if item is None:
        return {
            "status": "error",
            "error": "item_not_found",
            "message": f"No inventory record for item '{item_id}'.",
        }
    stock = item["stock_count"]
    return {
        "status": "success",
        "item_id": item["item_id"],
        "stock_count": stock,
        "available": stock > 0,  # availability is derived, never stored
    }


# ---------------------------------------------------------------------------
# Write tools (side-effecting — never cached)
# ---------------------------------------------------------------------------
def initiate_exchange(order_id):
    """Initiate an exchange for an order — IDEMPOTENTLY.

    Writes exactly one row into the exchanges table. Because exchanges.order_id
    is UNIQUE, a second attempt for the same order can never create a duplicate:
    this function detects the existing exchange up front and returns a structured
    'exchange_already_initiated' error that tells the caller to request a RETURN
    instead. That is the database-level belt-and-braces behind the agent's own
    idempotency guard — the exchange can be requested any number of times and the
    world still ends up with at most one exchange per order.
    """
    with connect() as conn, conn.cursor() as cur:
        # The order must exist before we act on it.
        cur.execute("SELECT order_id FROM orders WHERE order_id = %s", (order_id,))
        if cur.fetchone() is None:
            return {
                "status": "error",
                "error": "order_not_found",
                "message": f"Cannot exchange unknown order '{order_id}'.",
            }

        # Idempotency check: has an exchange already been initiated?
        cur.execute(
            "SELECT exchange_reference FROM exchanges WHERE order_id = %s",
            (order_id,),
        )
        existing = cur.fetchone()
        if existing is not None:
            return {
                "status": "error",
                "error": "exchange_already_initiated",
                "message": (
                    f"An exchange ({existing['exchange_reference']}) was already "
                    f"initiated for order '{order_id}'. Do not initiate another "
                    f"exchange — request a return for this order instead."
                ),
                "order_id": order_id,
                "exchange_reference": existing["exchange_reference"],
            }

        # Deterministic reference derived from the order id (e.g. EXC-1001).
        exchange_reference = f"EXC-{order_id.split('-')[-1]}"
        cur.execute(
            "INSERT INTO exchanges (order_id, exchange_reference) VALUES (%s, %s)",
            (order_id, exchange_reference),
        )
        # `with connect()` commits automatically on a clean exit.

    return {
        "status": "success",
        "order_id": order_id,
        "exchange_reference": exchange_reference,
    }


def request_return(order_id, reason):
    """Request a return for an order: records it in the returns audit log.

    This is the resolution the agent falls back to when a customer asks to
    exchange an order whose exchange has already been initiated (idempotency):
    rather than duplicating the exchange, we open a return for that order.
    """
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT order_id FROM orders WHERE order_id = %s", (order_id,))
        if cur.fetchone() is None:
            return {
                "status": "error",
                "error": "order_not_found",
                "message": f"Cannot open a return for unknown order '{order_id}'.",
            }

        # Deterministic reference derived from the order id (e.g. RET-1004).
        return_reference = f"RET-{order_id.split('-')[-1]}"
        cur.execute(
            """
            INSERT INTO returns (order_id, return_reference, reason)
            VALUES (%s, %s, %s)
            """,
            (order_id, return_reference, reason),
        )

    return {
        "status": "success",
        "order_id": order_id,
        "return_reference": return_reference,
        "reason": reason,
    }


def process_refund(order_id, reason):
    """Issue a refund: records it in the refunds audit log and returns details."""
    with connect() as conn, conn.cursor() as cur:
        # The order must exist before we touch money (belt-and-braces: the
        # agent's money-safety guardrail already blocks unverified orders).
        cur.execute("SELECT amount FROM orders WHERE order_id = %s", (order_id,))
        order = cur.fetchone()
        if order is None:
            return {
                "status": "error",
                "error": "order_not_found",
                "message": f"Cannot refund unknown order '{order_id}'.",
            }

        amount = order["amount"]
        # Deterministic reference derived from the order id (e.g. REF-1002).
        refund_reference = f"REF-{order_id.split('-')[-1]}"

        cur.execute(
            """
            INSERT INTO refunds (order_id, refund_reference, amount_refunded, reason)
            VALUES (%s, %s, %s, %s)
            """,
            (order_id, refund_reference, amount, reason),
        )
        # `with connect()` commits automatically on a clean exit.

    return {
        "status": "success",
        "order_id": order_id,
        "refund_reference": refund_reference,
        "amount_refunded": float(amount),  # Decimal -> float for JSON
        "reason": reason,
    }


def notify_customer(email, message):
    """Record a confirmation email in the notifications log; returns recipient."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO notifications (email, message) VALUES (%s, %s)",
            (email, message),
        )

    # Keep the console echo so the CLI run still shows the email body.
    print("=" * 60)
    print(f"EMAIL TO: {email}")
    print("-" * 60)
    print(message)
    print("=" * 60)
    return {
        "status": "success",
        "delivered_to": email,
    }


# ---------------------------------------------------------------------------
# Smoke test (requires the DB up: `docker compose up -d` then `python init_db.py`)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print(">>> lookup_order('ORD-1001')  (exchange path)")
    print(lookup_order("ORD-1001"))
    print()

    print(">>> lookup_order('ORD-9999')  (error path)")
    print(lookup_order("ORD-9999"))
    print()

    print(">>> check_inventory('ITM-TSHIRT')  (in stock)")
    print(check_inventory("ITM-TSHIRT"))
    print()

    print(">>> check_inventory('ITM-HEADPHONES')  (out of stock)")
    print(check_inventory("ITM-HEADPHONES"))
    print()

    print(">>> initiate_exchange('ORD-1004')  (idempotency: already initiated)")
    print(initiate_exchange("ORD-1004"))
    print()

    print(">>> request_return('ORD-1004', 'exchange already in flight')")
    print(request_return("ORD-1004", "exchange already in flight"))
    print()

    print(">>> process_refund('ORD-1002', 'replacement unavailable')")
    print(process_refund("ORD-1002", "replacement unavailable"))
    print()

    print(">>> notify_customer(...)")
    print(notify_customer("asha.mehta@example.com", "Hi Asha, your exchange is confirmed."))

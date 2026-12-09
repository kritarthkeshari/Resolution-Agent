"""
schemas.py — Phase 2  (+ AI optimization 1: schema compaction)

Decision-Making Resolution Agent
Declarative tool contracts (schemas) exposed to the language model.

Author: Kritarth Keshari

NOTE: The model cannot see the function code in tools.py — it only sees these
declarative schemas. Each schema follows the Anthropic Messages API tool
format: a dict with "name", "description", and "input_schema" (a JSON Schema
object with "properties", typed fields, and a "required" list).

OPTIMIZATION — SCHEMA COMPACTION:
The tools + system prompt are re-sent on EVERY model invocation, so every word
here is paid for on every turn. These descriptions were trimmed to the shortest
form that still keeps each tool unambiguous and preserves the decision rules
(especially process_refund's money-safety wording). Shorter schema = fewer
input tokens per turn = lower cost and latency, multiplied across all turns.
"""

LOOKUP_ORDER_SCHEMA = {
    "name": "lookup_order",
    "description": (
        "Look up an order by id. Call FIRST, before any action. Returns the "
        "customer name/email, item_id/name, amount, status, exchange_eligible, "
        "and exchange_initiated (true if an exchange is ALREADY in flight for "
        "this order — if so, never exchange again; request a return instead). "
        "Unknown id returns status 'error'."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "description": "Order id, e.g. 'ORD-1001', exactly as given.",
            }
        },
        "required": ["order_id"],
    },
}

CHECK_INVENTORY_SCHEMA = {
    "name": "check_inventory",
    "description": (
        "Check warehouse stock for an item_id (from lookup_order). Returns "
        "stock_count and 'available' (true when stock_count > 0). An exchange "
        "is only possible when available is true."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "item_id": {
                "type": "string",
                "description": "item_id returned by lookup_order, e.g. 'ITM-TSHIRT'.",
            }
        },
        "required": ["item_id"],
    },
}

INITIATE_EXCHANGE_SCHEMA = {
    "name": "initiate_exchange",
    "description": (
        "Initiate a free replacement EXCHANGE for an order. Call ONLY when the "
        "order is exchange_eligible, the item is available, AND exchange_initiated "
        "is false. This is idempotent: if an exchange already exists it returns "
        "status 'error' (exchange_already_initiated) — then request a return "
        "instead. Returns exchange_reference."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "description": "Order id already confirmed to exist via lookup_order.",
            }
        },
        "required": ["order_id"],
    },
}

REQUEST_RETURN_SCHEMA = {
    "name": "request_return",
    "description": (
        "Open a RETURN for an order. Use when the customer asks to exchange an "
        "order whose exchange was ALREADY initiated (exchange_initiated is true, "
        "or initiate_exchange reported exchange_already_initiated): do not "
        "duplicate the exchange — request a return for that order. Returns "
        "return_reference."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "description": "Order id already confirmed to exist via lookup_order.",
            },
            "reason": {
                "type": "string",
                "description": "Short reason, e.g. 'exchange already in flight'.",
            },
        },
        "required": ["order_id", "reason"],
    },
}

PROCESS_REFUND_SCHEMA = {
    "name": "process_refund",
    "description": (
        "Issue a FINANCIAL REFUND to the original payment method. Moves real "
        "money and is irreversible: call ONLY when an exchange is impossible "
        "(order not exchange_eligible, or item not available). Never refund an "
        "order not successfully looked up first. Returns refund_reference and "
        "amount_refunded."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "description": "Order id already confirmed to exist via lookup_order.",
            },
            "reason": {
                "type": "string",
                "description": "Short reason, e.g. 'out of stock' or 'not exchange eligible'.",
            },
        },
        "required": ["order_id", "reason"],
    },
}

NOTIFY_CUSTOMER_SCHEMA = {
    "name": "notify_customer",
    "description": (
        "Send the customer a confirmation email summarizing the resolution "
        "(exchange or refund). Call LAST, after the resolution is executed. "
        "Returns the delivered address."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "email": {
                "type": "string",
                "description": "Customer email from lookup_order.",
            },
            "message": {
                "type": "string",
                "description": "Full confirmation body, clear and polite.",
            },
        },
        "required": ["email", "message"],
    },
}

# The full collection passed to the model on every invocation.
TOOL_SCHEMAS = [
    LOOKUP_ORDER_SCHEMA,
    CHECK_INVENTORY_SCHEMA,
    INITIATE_EXCHANGE_SCHEMA,
    REQUEST_RETURN_SCHEMA,
    PROCESS_REFUND_SCHEMA,
    NOTIFY_CUSTOMER_SCHEMA,
]


if __name__ == "__main__":
    import json

    print(f"Defined {len(TOOL_SCHEMAS)} tool schemas:\n")
    for schema in TOOL_SCHEMAS:
        print(json.dumps(schema, indent=2))
        print()

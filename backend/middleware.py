"""
middleware.py — AI optimization 2: payload pruning

Decision-Making Resolution Agent
A middleware layer that prunes tool-result payloads before they are fed back
into the conversation state.

Author: Kritarth Keshari

WHY THIS EXISTS (the "over-fetching" problem):
A tool often returns MORE fields than the model actually needs for its next
decision. Every one of those fields is serialized to JSON and appended to the
message history — and the whole history is re-sent to the model on every later
turn. So an unused field is not paid for once; it is paid for on every
subsequent invocation. Pruning the payload down to the fields the model truly
needs shrinks the running history and cuts tokens/cost/latency.

HOW IT WORKS:
`prune_payload(tool_name, result)` projects each tool's result onto an
allow-list of fields (KEEP_FIELDS). Anything not on the list is dropped.
Error payloads are passed through UNTOUCHED — the model needs the full error
(error code + message) to self-correct, so we never prune those.

This is deliberately a thin, declarative projection so it is easy to audit:
to expose a new field to the model you add it to the allow-list; anything you
forget to add simply never reaches the model.
"""

# Per-tool allow-list: the fields the MODEL needs to see from each result.
# "status" is kept everywhere so the model can tell success from error.
#
# Notable prune: lookup_order's `order_status` ("delivered") is never used in
# any decision or in the confirmation email, so it is dropped as dead weight.
KEEP_FIELDS = {
    "lookup_order": {
        "status",
        "order_id",         # needed to reference / refund the order
        "customer_name",    # used in the confirmation email greeting
        "customer_email",   # needed by notify_customer
        "item_id",          # needed by check_inventory
        "item_name",        # used in the summary / email
        "amount",           # informative for refund + summary
        "exchange_eligible",  # drives the exchange-vs-refund decision
        "exchange_initiated",  # idempotency: true -> return instead of exchange
        # dropped: "order_status"  (over-fetch — never used downstream)
    },
    "check_inventory": {
        "status",
        "item_id",
        "stock_count",
        "available",        # drives the exchange-vs-refund decision
    },
    "initiate_exchange": {
        "status",
        "order_id",
        "exchange_reference",
    },
    "request_return": {
        "status",
        "order_id",
        "return_reference",
        # dropped: "reason"  (the model supplied it; echoing it back is waste)
    },
    "process_refund": {
        "status",
        "order_id",
        "refund_reference",
        "amount_refunded",
        # dropped: "reason"  (the model supplied it; echoing it back is waste)
    },
    "notify_customer": {
        "status",
        "delivered_to",
    },
}


def prune_payload(tool_name, result):
    """
    Project a tool result onto its allow-list of model-relevant fields.

    Parameters
    ----------
    tool_name : str
        The tool that produced `result`.
    result : dict
        The raw structured result returned by the tool.

    Returns
    -------
    dict
        A new dict containing only the allow-listed fields. The input is not
        mutated. Error payloads (status == 'error') and any tool without a
        rule, or any non-dict result, are returned unchanged so no diagnostic
        information is ever lost.
    """
    if not isinstance(result, dict):
        return result

    # Never prune errors: the model needs the full error to recover.
    if result.get("status") == "error":
        return result

    keep = KEEP_FIELDS.get(tool_name)
    if keep is None:
        # No rule for this tool -> pass through untouched (fail-safe).
        return result

    return {k: v for k, v in result.items() if k in keep}


if __name__ == "__main__":
    import json

    full = {
        "status": "success",
        "order_id": "ORD-1001",
        "customer_name": "Asha Mehta",
        "customer_email": "asha.mehta@example.com",
        "item_id": "ITM-TSHIRT",
        "item_name": "Cotton T-Shirt",
        "amount": 24.99,
        "order_status": "delivered",   # <- the over-fetched field
        "exchange_eligible": True,
    }
    print("before:", json.dumps(full))
    print("after :", json.dumps(prune_payload("lookup_order", full)))

    err = {"status": "error", "error": "order_not_found", "message": "No order ORD-9999."}
    print("error passthrough:", json.dumps(prune_payload("lookup_order", err)))

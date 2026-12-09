"""
app.py — Resolution Console (web front end)

Decision-Making Resolution Agent
A thin Flask server that puts a premium web UI in front of the agent and
streams its reasoning to the browser live.

Author: Kritarth Keshari

WHAT IT DOES
------------
* Serves the single-page "Resolution Console" UI from ./static.
* POST /api/resolve streams the agent's work as newline-delimited JSON
  (NDJSON): one event per line, flushed as it happens, so the UI can animate
  every model turn, tool call, guardrail check and the final resolution.

TWO MODES (chosen per request, reported to the UI)
--------------------------------------------------
* "demo"  — the default. A deterministic walkthrough that drives the REAL
  pipeline (validate_tool_args -> check_refund_allowed -> dispatch_tool ->
  prune_payload, with the live TTL cache) along the documented decision tree.
  Needs NO API key and no network, so the console always works and always
  shows the genuine guardrail + optimization machinery.
* "live"  — calls the real hand-written ReAct loop in agent.run_agent(), which
  lets Claude decide every step. Requires ANTHROPIC_API_KEY. The loop's
  on_event hook is piped straight to the browser.

Run:
    python app.py          # then open http://127.0.0.1:5000
"""

import json
import os
import queue
import re
import threading
import time

from flask import Flask, Response, request, send_from_directory

import tools
from dispatcher import dispatch_tool, cache_stats, clear_cache
from guardrails import validate_tool_args, check_refund_allowed, check_exchange_allowed
from middleware import prune_payload
from ratelimit import RateLimiter

# Serve the built React app (frontend/dist) when it exists. In development the
# Vite dev server (npm run dev, port 5173) serves the UI and proxies /api here,
# so this static folder is only used after `npm run build`.
_DIST = os.path.join(os.path.dirname(__file__), "frontend", "dist")
app = Flask(__name__, static_folder=_DIST, static_url_path="")

# The agent's canonical model id, surfaced in the UI header. Read from the same
# env vars as agent.py so the UI and the loop always agree.
MODEL_LABEL = os.environ.get("AGENT_MODEL", "claude-haiku-5-5")
MAX_ITERATIONS = int(os.environ.get("AGENT_MAX_ITERATIONS", "5"))

# Inbound rate limiter for POST /api/resolve (Redis-backed, in-memory fallback).
# Configured by RATE_LIMIT_REQUESTS / RATE_LIMIT_WINDOW_S — see ratelimit.py.
_LIMITER = RateLimiter()

_ORDER_RE = re.compile(r"ORD-\d+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _ndjson(event):
    """Serialize one event dict as a single NDJSON line."""
    return json.dumps(event) + "\n"


def _sample_orders():
    """A compact description of the seeded orders for the UI's quick picks."""
    return [
        {
            "id": "ORD-1001",
            "customer": "Asha Mehta",
            "item": "Cotton T-Shirt",
            "outcome": "exchange",
            "hint": "eligible · in stock",
            "text": "Hi, my order ORD-1001 arrived damaged and I'd like it sorted out.",
        },
        {
            "id": "ORD-1002",
            "customer": "Liam Carter",
            "item": "Wireless Headphones",
            "outcome": "refund",
            "hint": "eligible · out of stock",
            "text": "My order ORD-1002 came broken, please help.",
        },
        {
            "id": "ORD-1003",
            "customer": "Priya Nair",
            "item": "Ceramic Mug",
            "outcome": "refund",
            "hint": "not exchange-eligible",
            "text": "Order ORD-1003 is defective, I want this resolved.",
        },
        {
            "id": "ORD-1004",
            "customer": "Noah Fischer",
            "item": "Cotton T-Shirt",
            "outcome": "return",
            "hint": "exchange already initiated",
            "text": "Hi, please exchange my order ORD-1004 — it arrived damaged.",
        },
        {
            "id": "ORD-9999",
            "customer": "—",
            "item": "unknown",
            "outcome": "not_found",
            "hint": "no such order",
            "text": "Please look into my order ORD-9999, the item is damaged.",
        },
    ]


# ---------------------------------------------------------------------------
# Demo resolver — deterministic, drives the REAL modules, no API key needed.
# ---------------------------------------------------------------------------
def _demo_events(message):
    """Yield the resolution event stream for `message` without the LLM.

    Mirrors agent.SYSTEM_PROMPT's decision tree exactly, but runs it through
    the genuine validation / dispatch / cache / pruning / money-safety code so
    the console shows the real machinery, not a mock of it.
    """
    clear_cache()  # cold cache for a clean, repeatable demo
    verified_order_ids = set()
    exchanged_order_ids = set()  # orders with an exchange in flight (idempotency)
    pace = 0.5  # seconds between steps, so the UI can breathe
    turn = 0

    def run_tool(name, args):
        """Validate + (refund/exchange gates) + dispatch + prune one tool, as the loop does."""
        before = cache_stats()["hits"]
        ok, err = validate_tool_args(name, args)
        if not ok:
            return err, err, False
        if name == "process_refund":
            ok, err = check_refund_allowed(args, verified_order_ids)
            if not ok:
                return err, err, False
        if name == "initiate_exchange":
            ok, err = check_exchange_allowed(args, exchanged_order_ids)
            if not ok:
                return err, err, False
        result = dispatch_tool(name, args)
        cached = cache_stats()["hits"] > before
        if isinstance(result, dict) and result.get("status") == "success":
            if name == "lookup_order":
                verified_order_ids.add(result.get("order_id"))
                if result.get("exchange_initiated"):
                    exchanged_order_ids.add(result.get("order_id"))
            elif name == "initiate_exchange":
                exchanged_order_ids.add(result.get("order_id"))
        return result, prune_payload(name, result), cached

    def tool_event(name, args):
        nonlocal turn
        turn += 1
        yield {"type": "turn", "n": turn, "max": MAX_ITERATIONS}
        time.sleep(pace * 0.6)
        result, pruned, cached = run_tool(name, args)
        is_error = isinstance(result, dict) and result.get("status") == "error"
        yield {
            "type": "tool",
            "name": name,
            "input": args,
            "result": pruned,
            "is_error": is_error,
            "cached": bool(cached),
        }
        time.sleep(pace)
        tool_event.last = (result, pruned, is_error)

    # --- Pull the order id out of the free-text complaint. ---
    match = _ORDER_RE.search(message or "")
    if not match:
        turn += 1
        yield {"type": "turn", "n": turn, "max": MAX_ITERATIONS}
        time.sleep(pace)
        yield {
            "type": "final",
            "resolution": "not_found",
            "text": (
                "I couldn't spot an order number in your message. Could you send "
                "the order id (it looks like ORD-1001) so I can look it up? I "
                "haven't made any changes."
            ),
        }
        return

    order_id = match.group(0).upper()

    # --- Step 1: always look the order up first. ---
    for ev in tool_event("lookup_order", {"order_id": order_id}):
        yield ev
    lookup_result, lookup_pruned, lookup_error = tool_event.last

    if lookup_error:
        turn_final = {
            "type": "final",
            "resolution": "not_found",
            "text": (
                f"I couldn't find an order with id '{order_id}'. Could you "
                f"double-check the number and send it again? I haven't issued "
                f"any refund or exchange — I never act on an order I can't verify."
            ),
        }
        time.sleep(pace * 0.5)
        yield turn_final
        return

    name = lookup_pruned.get("customer_name")
    email = lookup_pruned.get("customer_email")
    item_id = lookup_pruned.get("item_id")
    item = lookup_pruned.get("item_name")
    amount = lookup_pruned.get("amount")
    eligible = lookup_pruned.get("exchange_eligible")
    already_exchanged = lookup_pruned.get("exchange_initiated")

    resolution = None
    refund_ref = None
    exchange_ref = None
    return_ref = None

    if already_exchanged:
        # --- Idempotency: an exchange is already in flight for this order. ---
        # The customer is asking (again) to exchange, but re-exchanging would
        # duplicate the action. We open a RETURN for the order instead.
        resolution = "return"
        for ev in tool_event(
            "request_return",
            {"order_id": order_id, "reason": "exchange already initiated"},
        ):
            yield ev
        return_result, _, _ = tool_event.last
        return_ref = return_result.get("return_reference")
        body = (
            f"Hi {name}, thanks for getting in touch about your {item} "
            f"(order {order_id}). An exchange for this order was already set up, "
            f"so rather than start a second one we've opened a return for you "
            f"(ref {return_ref}). You'll receive the return label by email "
            f"shortly.\n\n— Support"
        )
        for ev in tool_event("notify_customer", {"email": email, "message": body}):
            yield ev
    elif eligible:
        # --- Step 2: eligible -> check stock before deciding. ---
        for ev in tool_event("check_inventory", {"item_id": item_id}):
            yield ev
        _, inv_pruned, _ = tool_event.last
        available = inv_pruned.get("available")

        if available:
            resolution = "exchange"
            for ev in tool_event("initiate_exchange", {"order_id": order_id}):
                yield ev
            exchange_result, _, _ = tool_event.last
            exchange_ref = exchange_result.get("exchange_reference")
            body = (
                f"Hi {name}, thanks for flagging the issue with your {item} "
                f"(order {order_id}). Good news — it's eligible for an exchange "
                f"and we have it in stock, so a free replacement is on its way at "
                f"no cost to you (ref {exchange_ref}). Tracking details will "
                f"follow shortly.\n\n— Support"
            )
            for ev in tool_event("notify_customer", {"email": email, "message": body}):
                yield ev
        else:
            resolution = "refund"
            for ev in tool_event(
                "process_refund", {"order_id": order_id, "reason": "replacement out of stock"}
            ):
                yield ev
            refund_result, _, _ = tool_event.last
            refund_ref = refund_result.get("refund_reference")
            body = (
                f"Hi {name}, we're sorry your {item} (order {order_id}) arrived "
                f"with a problem. The replacement is currently out of stock, so "
                f"we've issued a full refund of ${amount:.2f} to your original payment "
                f"method (ref {refund_ref}). It should appear within 5–7 business "
                f"days.\n\n— Support"
            )
            for ev in tool_event("notify_customer", {"email": email, "message": body}):
                yield ev
    else:
        # --- Not exchange-eligible -> straight to refund. ---
        resolution = "refund"
        for ev in tool_event(
            "process_refund", {"order_id": order_id, "reason": "order not exchange eligible"}
        ):
            yield ev
        refund_result, _, _ = tool_event.last
        refund_ref = refund_result.get("refund_reference")
        body = (
            f"Hi {name}, we're sorry your {item} (order {order_id}) was defective. "
            f"This order isn't eligible for an exchange, so we've issued a full "
            f"refund of ${amount:.2f} to your original payment method (ref {refund_ref}). "
            f"It should appear within 5–7 business days.\n\n— Support"
        )
        for ev in tool_event("notify_customer", {"email": email, "message": body}):
            yield ev

    # --- Final closing summary (the model's last text turn). ---
    turn_final_n = turn + 1
    yield {"type": "turn", "n": turn_final_n, "max": MAX_ITERATIONS}
    time.sleep(pace * 0.6)
    if resolution == "exchange":
        text = (
            f"All sorted, {name}. Order {order_id} ({item}) qualified for an "
            f"exchange and the item was in stock, so a free replacement is on its "
            f"way (ref {exchange_ref}) — no refund needed. A confirmation email "
            f"has gone to {email}."
        )
    elif resolution == "return":
        text = (
            f"All sorted, {name}. Order {order_id} ({item}) already had an "
            f"exchange in flight, so instead of starting another one I opened a "
            f"return for you (ref {return_ref}) and emailed the details to {email}."
        )
    else:
        text = (
            f"Done, {name}. A replacement for the {item} wasn't possible, so I've "
            f"refunded ${amount:.2f} to your original payment method (ref {refund_ref}) "
            f"for order {order_id} and emailed confirmation to {email}."
        )
    yield {
        "type": "final",
        "resolution": resolution,
        "text": text,
        "details": {
            "customer_name": name,
            "customer_email": email,
            "item_name": item,
            "order_id": order_id,
            "amount": amount,
            "refund_reference": refund_ref,
            "exchange_reference": exchange_ref,
            "return_reference": return_ref,
        },
    }


# ---------------------------------------------------------------------------
# Live resolver — the real ReAct loop, piped through its on_event hook.
# ---------------------------------------------------------------------------
def _live_events(message):
    """Run agent.run_agent in a worker thread, yielding its events as they fire."""
    from agent import run_agent  # imported lazily so demo mode never needs the SDK

    q: "queue.Queue[dict]" = queue.Queue()
    DONE = {"type": "__done__"}

    def worker():
        try:
            run_agent(message, verbose=False, on_event=q.put)
        except Exception as exc:  # noqa: BLE001 - surface any failure to the UI
            q.put({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            q.put(DONE)

    threading.Thread(target=worker, daemon=True).start()

    while True:
        event = q.get()
        if event is DONE:
            break
        yield event


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    index_html = os.path.join(_DIST, "index.html")
    if os.path.exists(index_html):
        return send_from_directory(_DIST, "index.html")
    # No production build yet — point the developer at the dev server.
    return (
        "<pre style='font:15px/1.6 ui-monospace;max-width:640px;margin:12vh auto;"
        "color:#cbd5e1;background:#0a0a16;padding:28px;border-radius:14px'>"
        "Resolution Console API is running.\n\n"
        "The React UI hasn't been built yet. Either:\n\n"
        "  • Dev:   cd frontend &amp;&amp; npm run dev   (opens http://localhost:5173)\n"
        "  • Build: cd frontend &amp;&amp; npm run build (then reload this page)\n"
        "</pre>"
    )


@app.get("/api/meta")
def meta():
    """UI bootstrap: model id, seeded orders, and whether live mode is possible."""
    return {
        "model": MODEL_LABEL,
        "max_iterations": MAX_ITERATIONS,
        "live_available": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "orders": _sample_orders(),
    }


def _client_identity():
    """Who a request counts against for rate limiting.

    The socket peer address. If this app is ever deployed behind a reverse
    proxy, every request would appear to come from the proxy — then derive the
    identity from a trusted X-Forwarded-For hop (or an API key / user id)
    instead, never from a header the client can set freely.
    """
    return request.remote_addr or "unknown"


@app.post("/api/resolve")
def resolve():
    # --- Inbound rate limit: checked before any agent or DB work happens. ---
    decision = _LIMITER.check(_client_identity())
    rl_headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
    }
    if not decision.allowed:
        return (
            {
                "error": "rate_limited",
                "message": (
                    f"Too many resolution requests. The limit is {decision.limit} "
                    f"per {_LIMITER.window_s}s - please try again in "
                    f"{decision.retry_after}s."
                ),
                "retry_after": decision.retry_after,
            },
            429,
            {**rl_headers, "Retry-After": str(decision.retry_after)},
        )

    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()
    mode = payload.get("mode") or "demo"

    if not message:
        return {"error": "empty_message"}, 400, rl_headers

    live_available = bool(os.environ.get("ANTHROPIC_API_KEY"))
    use_live = mode == "live" and live_available
    effective_mode = "live" if use_live else "demo"

    def stream():
        yield _ndjson({"type": "start", "mode": effective_mode, "model": MODEL_LABEL})
        if mode == "live" and not live_available:
            yield _ndjson(
                {
                    "type": "notice",
                    "text": "No ANTHROPIC_API_KEY found — running the deterministic demo instead.",
                }
            )
        try:
            source = _live_events(message) if use_live else _demo_events(message)
            for event in source:
                yield _ndjson(event)
        except Exception as exc:  # noqa: BLE001 - never leave the stream hanging
            yield _ndjson({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        yield _ndjson({"type": "done"})

    return Response(
        stream(),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", **rl_headers},
    )


if __name__ == "__main__":
    # Host/port are configurable via env (default 127.0.0.1:5000).
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    # threaded=True so the NDJSON stream for one request doesn't block others.
    app.run(host=host, port=port, debug=False, threaded=True)

"""
agent.py — Phase 5 (hardened)

Decision-Making Resolution Agent
The ReAct state loop, hand-written on the raw Anthropic Messages API,
with guardrails: a strict iteration ceiling + human escalation, graceful
error recovery fed back into state, and validation of model-supplied args.

Author: Kritarth Keshari

NOTE: This is a BY-HAND agent loop. It uses only the raw Anthropic Messages
API (`pip install anthropic`) — no Claude Agent SDK and no agent framework.
The loop, the tool_use detection, the dispatch, the argument validation, and
the state feedback are all written explicitly here.

The only real external call in the whole project is client.messages.create()
(the model's reasoning). Every "action" the model takes is routed through the
whitelisted dispatcher in dispatcher.py, which can only reach the mock
functions in tools.py.

Guardrails (Phase 5):
  * Execution ceiling: at most MAX_ITERATIONS model invocations; on reaching
    it the loop halts and flags the session for human escalation.
  * Graceful recovery: tool/validation errors are returned as structured
    payloads and fed back into state so the model can self-correct.
  * Argument validation: model-supplied args are checked against the schema
    before any tool runs.
  * Money safety: a refund can never fire on an unverified / hallucinated
    order id — the order must have been successfully looked up first.
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import anthropic

from schemas import TOOL_SCHEMAS
from dispatcher import dispatch_tool
from guardrails import validate_tool_args, check_refund_allowed, check_exchange_allowed
from middleware import prune_payload

# Lock guarding the shared per-session state sets (verified + exchanged order
# ids), since multiple tool calls in one turn may run on separate threads
# (optimization 3).
_STATE_LOCK = threading.Lock()

# Current Claude model id (Claude 5 family). Haiku is the fastest, cheapest
# option; swap for "claude-sonnet-5-5" (stronger) or another id if you prefer.
MODEL = "claude-haiku-5-5"
MAX_TOKENS = 1024

# Strict execution ceiling. If the agent has not produced a final answer after
# this many model invocations, it halts and escalates to a human.
MAX_ITERATIONS = 5

# OPTIMIZATION — PROMPT COMPACTION:
# The system prompt is re-sent on every model invocation, so it is trimmed to
# the shortest form that still carries the full decision logic and the
# money-safety rule. Same behavior, fewer input tokens per turn.
SYSTEM_PROMPT = (
    "You are an automated customer-order resolution specialist. Resolve the "
    "customer's reported order issue autonomously using the tools; decide "
    "which to call and in what order yourself.\n\n"
    "Steps:\n"
    "1. lookup_order to get details, exchange_eligible, and exchange_initiated.\n"
    "2. If exchange_eligible, check_inventory for the item.\n"
    "3. Resolve:\n"
    "   - If exchange_eligible AND available AND NOT exchange_initiated -> "
    "initiate_exchange (no refund).\n"
    "   - If exchange_initiated is already true (an exchange is in flight) -> "
    "do NOT exchange again; request_return for that order instead "
    "(idempotency).\n"
    "   - Otherwise (not eligible, or not available) -> process_refund to the "
    "original payment method.\n"
    "4. Always notify_customer with a summary, then give the customer a short "
    "polite summary.\n\n"
    "If the order id is not found, do not guess or retry — explain it was not "
    "found and ask the customer to verify it. Never refund an order you have "
    "not successfully looked up. Never initiate a second exchange for an order "
    "that already has one — request a return instead."
)


def _extract_tool_uses(response):
    """Return the list of tool_use content blocks in a model response."""
    return [block for block in response.content if block.type == "tool_use"]


def _extract_text(response):
    """Concatenate all text blocks in a model response into one string."""
    return "\n".join(
        block.text for block in response.content if block.type == "text"
    ).strip()


def _run_one_tool(tu, verified_order_ids, exchanged_order_ids):
    """
    Validate and execute a single model tool request, returning a structured
    result payload. Never raises — all failures come back as 'error' payloads
    so they can be fed back into the conversation state.

    Side effects (both lock-guarded, since tool calls in one turn may run on
    parallel threads):
      * records a successfully looked-up order id in verified_order_ids so a
        later refund can be authorized;
      * records an order whose exchange is in flight in exchanged_order_ids so a
        repeated exchange is blocked and redirected to a return (idempotency).
    """
    # --- Guardrail 1: validate the model-supplied arguments. ---
    ok, err = validate_tool_args(tu.name, tu.input)
    if not ok:
        return err

    # --- Guardrail 2: money safety — never refund an unverified order. ---
    if tu.name == "process_refund":
        ok, err = check_refund_allowed(tu.input, verified_order_ids)
        if not ok:
            return err

    # --- Guardrail 3: idempotency — never exchange the same order twice. ---
    if tu.name == "initiate_exchange":
        with _STATE_LOCK:
            snapshot = set(exchanged_order_ids)
        ok, err = check_exchange_allowed(tu.input, snapshot)
        if not ok:
            return err

    # --- Execute via the safe dispatcher (whitelist enforced there). ---
    result = dispatch_tool(tu.name, tu.input)

    if isinstance(result, dict) and result.get("status") == "success":
        # Track verified orders so refunds can later be authorized.
        if tu.name == "lookup_order":
            with _STATE_LOCK:
                verified_order_ids.add(result.get("order_id"))
                # An exchange already in flight at lookup time is the DB truth
                # the agent must honor — seed the idempotency set from it.
                if result.get("exchange_initiated"):
                    exchanged_order_ids.add(result.get("order_id"))
        # A fresh exchange we just initiated also makes further exchanges for
        # this order idempotent for the rest of the session.
        elif tu.name == "initiate_exchange":
            with _STATE_LOCK:
                exchanged_order_ids.add(result.get("order_id"))

    return result


def run_agent(user_message, verbose=True, on_event=None):
    """
    Run the hardened ReAct loop for a single customer request.

    Returns a dict:
      {
        "final_text": str | None,   # the model's closing summary (None if escalated)
        "tool_calls": [ {name, input, result}, ... ],  # trace of everything run
        "escalated": bool,          # True if the iteration ceiling was hit
      }

    on_event : callable | None
        Optional observer invoked as the loop progresses, so a UI can render
        the agent's reasoning live. It receives one dict per event:
          {"type": "turn",      "n": int, "max": int}
          {"type": "tool",      "name", "input", "result", "is_error"}
          {"type": "final",     "text": str}
          {"type": "escalated", "max": int}
        The callback is purely observational; it never affects the loop and any
        exception it raises is swallowed, so instrumentation can never break a
        resolution.
    """
    def _emit(event):
        if on_event is not None:
            try:
                on_event(event)
            except Exception:  # noqa: BLE001 - instrumentation must never break the loop
                pass

    client = anthropic.Anthropic()

    messages = [{"role": "user", "content": user_message}]
    verified_order_ids = set()
    exchanged_order_ids = set()  # orders with an exchange in flight (idempotency)
    trace = []

    for turn in range(1, MAX_ITERATIONS + 1):
        if verbose:
            print(f"\n----- model invocation #{turn}/{MAX_ITERATIONS} -----")
        _emit({"type": "turn", "n": turn, "max": MAX_ITERATIONS})

        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=TOOL_SCHEMAS,
            messages=messages,
        )

        # Record the assistant's raw blocks verbatim (required before results).
        messages.append({"role": "assistant", "content": response.content})

        tool_uses = _extract_tool_uses(response)

        # --- Tool call detection: a final text answer ends the loop. ---
        if response.stop_reason != "tool_use" or not tool_uses:
            final_text = _extract_text(response)
            if verbose:
                print("\n===== FINAL ANSWER =====")
                print(final_text)
            _emit({"type": "final", "text": final_text})
            return {
                "final_text": final_text,
                "tool_calls": trace,
                "escalated": False,
            }

        # --- Execution and state feedback. ---
        # OPTIMIZATION — parallel tool calling (optimization 3):
        # When the model requests several tools in one response, run them
        # concurrently instead of one-after-another. With N independent calls
        # that each take t, wall time drops from ~N*t to ~t. The dispatcher and
        # tools are already side-effect-safe, and the shared verified-order set
        # is lock-guarded, so concurrent execution is safe here.
        # (This workflow is mostly sequential — lookup -> inventory -> refund/
        # notify each depend on the previous — so the model usually emits one
        # tool per turn; the speed-up appears whenever it emits two or more.)
        if len(tool_uses) == 1:
            results = [
                _run_one_tool(tool_uses[0], verified_order_ids, exchanged_order_ids)
            ]
        else:
            with ThreadPoolExecutor(max_workers=len(tool_uses)) as pool:
                results = list(
                    pool.map(
                        lambda tu: _run_one_tool(
                            tu, verified_order_ids, exchanged_order_ids
                        ),
                        tool_uses,
                    )
                )

        # Build the tool_result blocks in the original order the model asked.
        tool_results = []
        for tu, result in zip(tool_uses, results):
            if verbose:
                print(f"  model -> tool_use: {tu.name}({json.dumps(tu.input)})")

            # Full result goes into the human-readable trace (for tests/debug).
            trace.append({"name": tu.name, "input": tu.input, "result": result})

            # OPTIMIZATION — payload pruning (optimization 2):
            # Only the model-relevant fields are sent back into the message
            # history, so the running context stays lean on every later turn.
            pruned = prune_payload(tu.name, result)

            is_error = isinstance(result, dict) and result.get("status") == "error"
            _emit(
                {
                    "type": "tool",
                    "name": tu.name,
                    "input": tu.input,
                    "result": pruned,
                    "is_error": is_error,
                }
            )

            if verbose:
                print(f"  tool_result: {json.dumps(pruned)}")

            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    # Structured (pruned) data as a JSON string, never prose.
                    "content": json.dumps(pruned),
                    # Mark error payloads so the model clearly sees the failure.
                    "is_error": isinstance(result, dict)
                    and result.get("status") == "error",
                }
            )

        messages.append({"role": "user", "content": tool_results})

    # --- Execution ceiling reached: halt and flag for human escalation. ---
    escalation = (
        f"[ESCALATION] The agent reached the maximum of {MAX_ITERATIONS} "
        f"iterations without resolving the request. The session has been "
        f"halted and flagged for review by a human specialist."
    )
    if verbose:
        print("\n" + escalation)
    _emit({"type": "escalated", "max": MAX_ITERATIONS})
    return {
        "final_text": None,
        "tool_calls": trace,
        "escalated": True,
    }


def _interactive_cli():
    """Interactive terminal front end: read customer requests and resolve them.

    Type a complaint at the prompt (e.g. mentioning order ORD-1001) and the
    agent resolves it. Type 'quit', 'exit', or press Ctrl-C to stop.
    Requires ANTHROPIC_API_KEY in your environment.
    """
    print("=" * 70)
    print("Decision-Making Resolution Agent  —  interactive mode")
    print("Describe the customer's order issue (include the order id).")
    print("Try: ORD-1001, ORD-1002, ORD-1003, or ORD-9999.")
    print("Type 'quit' or 'exit' to leave.")
    print("=" * 70)

    while True:
        try:
            request = input("\nCUSTOMER> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break

        if not request:
            continue
        if request.lower() in ("quit", "exit", "q"):
            print("Goodbye.")
            break

        run_agent(request, verbose=True)


if __name__ == "__main__":
    _interactive_cli()

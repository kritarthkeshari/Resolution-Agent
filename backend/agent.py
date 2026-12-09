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

Reliability:
  * Timeouts: each model request is bounded (LLM_TIMEOUT_S) and the whole
    resolution has a wall-clock budget (REQUEST_DEADLINE_S); DB calls are
    bounded in db.py.
  * Outbound rate limits: the SDK retries 429/529/5xx with exponential
    backoff + jitter (LLM_MAX_RETRIES), honoring Retry-After.
  * Graceful fallback: a still-failing turn is retried once on FALLBACK_MODEL;
    if that fails too, the session escalates to a human instead of crashing.
    (Inbound rate limiting of the HTTP API lives in ratelimit.py / app.py.)
"""

import contextvars
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import anthropic

from schemas import TOOL_SCHEMAS
from dispatcher import dispatch_tool
from guardrails import validate_tool_args, check_refund_allowed, check_exchange_allowed
from log import get_logger
from middleware import prune_payload

logger = get_logger("llm")

# Lock guarding the shared per-session state sets (verified + exchanged order
# ids), since multiple tool calls in one turn may run on separate threads
# (optimization 3).
_STATE_LOCK = threading.Lock()

# Current Claude model id (Claude 5 family). Haiku is the fastest, cheapest
# option; swap for "claude-sonnet-5-5" (stronger) or another id if you prefer.
MODEL = os.environ.get("AGENT_MODEL", "claude-haiku-5-5")
MAX_TOKENS = 1024

# GRACEFUL FALLBACK — if the primary model is overloaded, rate-limited, timing
# out or unreachable (after the SDK's own retries), the turn is retried ONCE on
# this alternate model before giving up. Set it equal to MODEL (or empty) to
# disable the model fallback.
FALLBACK_MODEL = os.environ.get("AGENT_FALLBACK_MODEL", "claude-sonnet-5-5")

# Strict execution ceiling. If the agent has not produced a final answer after
# this many model invocations, it halts and escalates to a human.
MAX_ITERATIONS = int(os.environ.get("AGENT_MAX_ITERATIONS", "5"))

# TIMEOUTS — three nested bounds, smallest first:
#   LLM_TIMEOUT_S        one model HTTP request (per attempt)
#   LLM_MAX_RETRIES      SDK retries per request on 408/409/429/5xx/529 and
#                        connection errors, with exponential backoff + jitter
#                        and honoring Retry-After (this is the OUTBOUND rate-limit
#                        handling: a 429 from the API is absorbed here)
#   REQUEST_DEADLINE_S   the whole resolution, all turns and tools included
LLM_TIMEOUT_S = float(os.environ.get("AGENT_LLM_TIMEOUT_S", "30"))
LLM_MAX_RETRIES = int(os.environ.get("AGENT_LLM_MAX_RETRIES", "3"))
REQUEST_DEADLINE_S = float(os.environ.get("AGENT_REQUEST_DEADLINE_S", "90"))

# Errors worth retrying on the fallback model: the service-side ones. A 400
# (bad request) or 401 (bad key) would fail identically on any model, so those
# are NOT fallback-eligible and escalate straight away.
_FALLBACK_STATUS = {429, 500, 502, 503, 504, 529}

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
        _log_guardrail("args_validation", tu, err)
        return err

    # --- Guardrail 2: money safety — never refund an unverified order. ---
    if tu.name == "process_refund":
        ok, err = check_refund_allowed(tu.input, verified_order_ids)
        if not ok:
            _log_guardrail("refund_unverified_order", tu, err)
            return err

    # --- Guardrail 3: idempotency — never exchange the same order twice. ---
    if tu.name == "initiate_exchange":
        with _STATE_LOCK:
            snapshot = set(exchanged_order_ids)
        ok, err = check_exchange_allowed(tu.input, snapshot)
        if not ok:
            _log_guardrail("exchange_idempotency", tu, err)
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


def _log_guardrail(guardrail, tu, err):
    """A guardrail stopped a model-requested tool call before it ran."""
    logger.warning(
        "guardrail_blocked",
        guardrail=guardrail,
        tool=tu.name,
        args=tu.input,  # redacted by the formatter (free text, e-mails)
        error=(err or {}).get("error"),
    )


def _classify_llm_error(exc):
    """Map an SDK exception to a stable, filterable error_kind."""
    if isinstance(exc, anthropic.APITimeoutError):
        return "timeout"
    if isinstance(exc, anthropic.APIConnectionError):
        return "connection"
    if isinstance(exc, anthropic.APIStatusError):
        code = exc.status_code
        if code == 400 and "credit" in str(exc).lower():
            return "credit_limit_reached"
        return {
            401: "auth",
            403: "permission",
            429: "rate_limited",
            529: "overloaded",
        }.get(code, "server_error" if code >= 500 else "bad_request")
    return "unknown"


def _usage(response):
    u = getattr(response, "usage", None)
    return (getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0)


def _logged_create(client, model, turn, request):
    """One messages.create() call, with an llm_call / llm_call_failed log line."""
    t0 = time.perf_counter()
    try:
        response = client.messages.create(model=model, **request)
    except anthropic.APIError as exc:
        logger.error(
            "llm_call_failed",
            model=model,
            turn=turn,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            error_kind=_classify_llm_error(exc),
            error_type=type(exc).__name__,
            http_status=getattr(exc, "status_code", None),
        )
        raise
    in_tok, out_tok = _usage(response)
    logger.info(
        "llm_call",
        model=model,
        turn=turn,
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        input_tokens=in_tok,
        output_tokens=out_tok,
        stop_reason=response.stop_reason,
    )
    return response


def _is_fallback_eligible(exc):
    """True when a model error is service-side, so another model might succeed."""
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in _FALLBACK_STATUS
    return False


def _call_model(client, messages, timeout, notify, turn=None):
    """One model turn with graceful fallback.

    Tries MODEL first (the SDK already retried it LLM_MAX_RETRIES times with
    backoff). If that still fails with a service-side error, retries the turn
    once on FALLBACK_MODEL and reports the switch through `notify`. Any other
    error — or a failure of the fallback too — is re-raised for the caller to
    escalate.
    """
    request = dict(
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        tools=TOOL_SCHEMAS,
        messages=messages,
        timeout=timeout,
    )
    try:
        return _logged_create(client, MODEL, turn, request)
    except anthropic.APIError as exc:
        if not FALLBACK_MODEL or FALLBACK_MODEL == MODEL or not _is_fallback_eligible(exc):
            raise
        logger.warning(
            "llm_fallback",
            turn=turn,
            from_model=MODEL,
            to_model=FALLBACK_MODEL,
            error_kind=_classify_llm_error(exc),
        )
        notify(
            f"Primary model {MODEL} unavailable ({type(exc).__name__}) — "
            f"retrying this turn on fallback model {FALLBACK_MODEL}."
        )
        return _logged_create(client, FALLBACK_MODEL, turn, request)


def run_agent(user_message, verbose=True, on_event=None):
    """
    Run the hardened ReAct loop for a single customer request.

    Returns a dict:
      {
        "final_text": str | None,   # the model's closing summary (None if escalated)
        "tool_calls": [ {name, input, result}, ... ],  # trace of everything run
        "escalated": bool,          # True if the session was handed to a human
        "escalation_reason": str | None,
            # "max_iterations"  — the iteration ceiling was hit
            # "deadline"        — REQUEST_DEADLINE_S ran out
            # "llm_unavailable" — the model (and its fallback) could not answer
      }

    on_event : callable | None
        Optional observer invoked as the loop progresses, so a UI can render
        the agent's reasoning live. It receives one dict per event:
          {"type": "turn",      "n": int, "max": int}
          {"type": "tool",      "name", "input", "result", "is_error"}
          {"type": "notice",    "text": str}   # e.g. switched to fallback model
          {"type": "final",     "text": str}
          {"type": "escalated", "max": int, "reason": str, "text": str}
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

    def _notify(text):
        if verbose:
            print(f"  [notice] {text}")
        _emit({"type": "notice", "text": text})

    def _escalate(reason, text):
        """Halt safely: nothing further runs, and a human takes over."""
        if verbose:
            print("\n[ESCALATION] " + text)
        logger.warning(
            "agent_escalated",
            escalation_reason=reason,
            turns=turns_used,
            tool_calls=len(trace),
            duration_ms=round((time.monotonic() - started) * 1000, 1),
            **tokens,
        )
        _emit({"type": "escalated", "max": MAX_ITERATIONS, "reason": reason, "text": text})
        return {
            "final_text": None,
            "tool_calls": trace,
            "escalated": True,
            "escalation_reason": reason,
        }

    # Per-request timeout + SDK-managed retries with exponential backoff.
    client = anthropic.Anthropic(timeout=LLM_TIMEOUT_S, max_retries=LLM_MAX_RETRIES)

    messages = [{"role": "user", "content": user_message}]
    verified_order_ids = set()
    exchanged_order_ids = set()  # orders with an exchange in flight (idempotency)
    trace = []
    started = time.monotonic()
    deadline = started + REQUEST_DEADLINE_S
    turns_used = 0
    tokens = {"input_tokens": 0, "output_tokens": 0}  # summed over the run (cost)

    logger.info(
        "agent_run_started",
        model=MODEL,
        max_iterations=MAX_ITERATIONS,
        deadline_s=REQUEST_DEADLINE_S,
    )

    for turn in range(1, MAX_ITERATIONS + 1):
        turns_used = turn
        # --- Overall deadline: never start a turn we have no time left for. ---
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _escalate(
                "deadline",
                f"The resolution exceeded its {REQUEST_DEADLINE_S:.0f}s time budget, "
                f"so the session was halted and flagged for a human specialist. "
                f"No further actions were taken.",
            )

        if verbose:
            print(f"\n----- model invocation #{turn}/{MAX_ITERATIONS} -----")
        _emit({"type": "turn", "n": turn, "max": MAX_ITERATIONS})

        # --- Model call: bounded by the per-request timeout AND the time left. ---
        try:
            response = _call_model(
                client, messages, timeout=min(LLM_TIMEOUT_S, remaining), notify=_notify,
                turn=turn,
            )
        except anthropic.APIError as exc:
            # Graceful fallback: the model is unreachable even after retries and
            # the fallback model. Fail SAFE — hand off to a human rather than
            # guess; any tool results already executed are kept in the trace.
            return _escalate(
                "llm_unavailable",
                f"The AI service could not be reached ({type(exc).__name__}), so the "
                f"session was handed to a human specialist instead of guessing. "
                f"Actions completed so far are recorded; nothing else was done.",
            )

        in_tok, out_tok = _usage(response)
        tokens["input_tokens"] += in_tok
        tokens["output_tokens"] += out_tok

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
            logger.info(
                "agent_run_completed",
                turns=turn,
                tool_calls=len(trace),
                tools=[c["name"] for c in trace],
                duration_ms=round((time.monotonic() - started) * 1000, 1),
                **tokens,
            )
            return {
                "final_text": final_text,
                "tool_calls": trace,
                "escalated": False,
                "escalation_reason": None,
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
            # Pool threads don't inherit contextvars, so each task runs in its own
            # copy of THIS thread's context — tool logs keep the request_id.
            # (One copy per task: a Context can't be entered by two threads.)
            contexts = [contextvars.copy_context() for _ in tool_uses]
            with ThreadPoolExecutor(max_workers=len(tool_uses)) as pool:
                results = list(
                    pool.map(
                        lambda ctx, tu: ctx.run(
                            _run_one_tool, tu, verified_order_ids, exchanged_order_ids
                        ),
                        contexts,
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
    return _escalate(
        "max_iterations",
        f"The agent reached its {MAX_ITERATIONS}-turn safety ceiling without "
        f"resolving the request, so the session was halted and flagged for a "
        f"human specialist.",
    )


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
    # The CLI already prints a human-readable trace, so the JSON logs go only to
    # the log file here (LOG_FILE, default logs/app.log), not the terminal.
    from log import configure_logging

    configure_logging(stream=False)
    _interactive_cli()

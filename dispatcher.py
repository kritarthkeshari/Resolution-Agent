"""
dispatcher.py — Phase 3

Decision-Making Resolution Agent
Tool registration (whitelist) + safe dispatch gatekeeper.

Author: Kritarth Keshari

NOTE: The model can only ask for a tool by name; it never executes anything
itself. This module is the single gate between the model's requests and the
real functions. The REGISTRY is an explicit whitelist mapping approved tool
names to the functions in tools.py. dispatch_tool() looks up the requested
name in that whitelist and either runs the function or returns a controlled
error payload. A name that is not in the registry is NEVER executed — the
dispatcher refuses it instead of raising, so the agent loop can feed the
refusal back to the model as state.
"""

import tools
from cache import get_cache, make_key

# ---------------------------------------------------------------------------
# Registry whitelist: tool name -> function object
# ---------------------------------------------------------------------------
# Only the four names below are callable. Anything the model names that is not
# a key here is rejected by the dispatcher.
REGISTRY = {
    "lookup_order": tools.lookup_order,
    "check_inventory": tools.check_inventory,
    "initiate_exchange": tools.initiate_exchange,
    "request_return": tools.request_return,
    "process_refund": tools.process_refund,
    "notify_customer": tools.notify_customer,
}

# ---------------------------------------------------------------------------
# OPTIMIZATION — in-memory TTL caching (optimization 4)
# ---------------------------------------------------------------------------
# Only READ-ONLY tools are cached. process_refund moves money and
# notify_customer sends an email, so they are side-effecting and MUST run every
# time — they are deliberately absent from this set.
READ_ONLY_TOOLS = {"lookup_order", "check_inventory"}

# One cache shared by all dispatches. get_cache() returns a Redis-backed shared
# cache when REDIS_URL points at a reachable server, and otherwise an in-memory
# cache — the dispatcher code below is identical either way.
_CACHE = get_cache()


def cache_stats():
    """Expose the shared cache's hit/miss stats (for benchmarking/teaching)."""
    return _CACHE.stats()


def clear_cache():
    """Empty the shared read-only cache and reset its hit/miss counters.

    Handy for deterministic demos and tests that want each run to start from a
    cold cache. Production code would rarely call this.
    """
    _CACHE.clear()


def dispatch_tool(tool_name, tool_args):
    """
    Safely execute a tool the model requested.

    Parameters
    ----------
    tool_name : str
        The name of the tool the model asked to invoke.
    tool_args : dict
        The keyword arguments the model supplied for that tool.

    Returns
    -------
    dict
        The tool's structured result on success, or a controlled error
        payload (status 'error') if the tool is not whitelisted or if the
        call fails. This function never raises for a bad request — every
        failure is returned as data so the agent loop can feed it back into
        the conversation state.
    """
    # --- Authorization check: is the tool on the whitelist? ---
    func = REGISTRY.get(tool_name)
    if func is None:
        return {
            "status": "error",
            "error": "tool_not_registered",
            "message": (
                f"Tool '{tool_name}' is not in the approved registry and will "
                f"not be executed. Allowed tools: {sorted(REGISTRY)}."
            ),
        }

    # --- Arguments must be a mapping we can expand as keyword args. ---
    if not isinstance(tool_args, dict):
        return {
            "status": "error",
            "error": "invalid_arguments",
            "message": (
                f"Arguments for tool '{tool_name}' must be an object/dict, "
                f"got {type(tool_args).__name__}."
            ),
        }

    # --- Cache lookup for read-only tools (fresh within the TTL window). ---
    cache_key = None
    if tool_name in READ_ONLY_TOOLS:
        cache_key = make_key(tool_name, tool_args)
        cached = _CACHE.get(cache_key)
        if cached is not None:
            return cached

    # --- Execute, converting any unexpected failure into a controlled error. ---
    try:
        result = func(**tool_args)
        # Cache only successful read-only results; never cache errors, money
        # movements, or email sends.
        if cache_key is not None and isinstance(result, dict) and result.get("status") == "success":
            _CACHE.set(cache_key, result)
        return result
    except TypeError as exc:
        # Wrong / missing / extra arguments supplied by the model.
        return {
            "status": "error",
            "error": "bad_arguments",
            "message": f"Could not call '{tool_name}': {exc}",
        }
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        return {
            "status": "error",
            "error": "tool_execution_failed",
            "message": f"Tool '{tool_name}' raised an unexpected error: {exc}",
        }


if __name__ == "__main__":
    print(">>> valid tool, valid args")
    print(dispatch_tool("lookup_order", {"order_id": "ORD-1001"}))
    print()

    print(">>> tool NOT in registry (rejected, not executed)")
    print(dispatch_tool("delete_database", {"order_id": "ORD-1001"}))
    print()

    print(">>> valid tool, missing required arg")
    print(dispatch_tool("process_refund", {"order_id": "ORD-1002"}))
    print()

    print(">>> valid tool, args not a dict")
    print(dispatch_tool("check_inventory", "ITM-TSHIRT"))

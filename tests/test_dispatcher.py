"""
tests/test_dispatcher.py

Decision-Making Resolution Agent — dispatcher whitelist / safe-dispatch tests.
Author: Kritarth Keshari

The dispatcher is the single gate between the model's requests and the real
functions. These tests cover only the paths that never touch the database:
  * a tool that is NOT on the whitelist must be refused, not executed, and
    never raise, and
  * arguments that are not a dict must be refused the same way.
They also assert the registry's shape — in particular that the money-moving and
email tools are NOT in the read-only cache set, which is a correctness rule the
cache depends on. (The happy-path tool execution needs PostgreSQL and lives in
the opt-in acceptance job, not here.)
"""

import dispatcher
from dispatcher import dispatch_tool, REGISTRY, READ_ONLY_TOOLS

EXPECTED_TOOLS = {
    "lookup_order",
    "check_inventory",
    "initiate_exchange",
    "request_return",
    "process_refund",
    "notify_customer",
}


def test_registry_whitelists_exactly_the_expected_tools():
    assert set(REGISTRY) == EXPECTED_TOOLS


def test_unregistered_tool_is_refused_not_executed():
    result = dispatch_tool("drop_all_tables", {"order_id": "ORD-1001"})
    assert result["status"] == "error"
    assert result["error"] == "tool_not_registered"


def test_non_dict_arguments_are_refused():
    # A registered tool, but args are a bare string -> refused before any call.
    result = dispatch_tool("check_inventory", "ITM-TSHIRT")
    assert result["status"] == "error"
    assert result["error"] == "invalid_arguments"


def test_only_read_only_tools_are_cacheable():
    # Money movement and email sends must run every time -> never cached.
    assert READ_ONLY_TOOLS == {"lookup_order", "check_inventory"}
    assert "process_refund" not in READ_ONLY_TOOLS
    assert "notify_customer" not in READ_ONLY_TOOLS
    assert "initiate_exchange" not in READ_ONLY_TOOLS


def test_clear_cache_is_callable():
    # Smoke test: clearing the shared cache must not raise (in-memory backend).
    dispatcher.clear_cache()
    assert "backend" in dispatcher.cache_stats()

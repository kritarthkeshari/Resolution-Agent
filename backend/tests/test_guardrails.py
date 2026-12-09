"""
tests/test_guardrails.py

Decision-Making Resolution Agent — argument validation + safety-gate tests.
Author: Kritarth Keshari

guardrails.py is the untrusted-input firewall: it validates the arguments the
model supplies and enforces the two rules that protect real customers —
  * money safety: never refund an order that was not looked up first, and
  * idempotency: never initiate a second exchange for the same order.
These are the behaviours that must hold on every single deployment, so they get
the most thorough coverage.
"""

from guardrails import (
    validate_tool_args,
    check_exchange_allowed,
    check_refund_allowed,
)


# ---------------------------------------------------------------------------
# validate_tool_args
# ---------------------------------------------------------------------------
def test_valid_args_pass():
    ok, err = validate_tool_args("lookup_order", {"order_id": "ORD-1001"})
    assert ok is True
    assert err is None


def test_missing_required_field_is_rejected():
    ok, err = validate_tool_args("lookup_order", {})
    assert ok is False
    assert err["error"] == "missing_required_argument"


def test_empty_string_counts_as_missing():
    ok, err = validate_tool_args("lookup_order", {"order_id": ""})
    assert ok is False
    assert err["error"] == "missing_required_argument"


def test_unexpected_argument_is_rejected():
    ok, err = validate_tool_args(
        "lookup_order", {"order_id": "ORD-1001", "sneaky": "x"}
    )
    assert ok is False
    assert err["error"] == "unexpected_argument"


def test_wrong_type_is_rejected():
    # order_id is declared as a string; an int must be refused.
    ok, err = validate_tool_args("lookup_order", {"order_id": 1001})
    assert ok is False
    assert err["error"] == "wrong_argument_type"


def test_unknown_tool_is_rejected():
    ok, err = validate_tool_args("drop_tables", {"order_id": "ORD-1001"})
    assert ok is False
    assert err["error"] == "unknown_tool"


def test_non_dict_arguments_are_rejected():
    ok, err = validate_tool_args("lookup_order", "ORD-1001")
    assert ok is False
    assert err["error"] == "invalid_arguments"


def test_multi_field_tool_validates_all_required():
    # process_refund requires BOTH order_id and reason.
    ok, _ = validate_tool_args(
        "process_refund", {"order_id": "ORD-1002", "reason": "out of stock"}
    )
    assert ok is True

    ok, err = validate_tool_args("process_refund", {"order_id": "ORD-1002"})
    assert ok is False
    assert err["error"] == "missing_required_argument"


# ---------------------------------------------------------------------------
# check_refund_allowed  (MONEY SAFETY)
# ---------------------------------------------------------------------------
def test_refund_blocked_for_unverified_order():
    ok, err = check_refund_allowed({"order_id": "ORD-9999"}, verified_order_ids=set())
    assert ok is False
    assert err["error"] == "refund_blocked_unverified_order"


def test_refund_allowed_for_verified_order():
    ok, err = check_refund_allowed(
        {"order_id": "ORD-1002"}, verified_order_ids={"ORD-1002"}
    )
    assert ok is True
    assert err is None


# ---------------------------------------------------------------------------
# check_exchange_allowed  (IDEMPOTENCY — the ORD-1004 rule)
# ---------------------------------------------------------------------------
def test_second_exchange_for_same_order_is_blocked():
    ok, err = check_exchange_allowed(
        {"order_id": "ORD-1004"}, exchanged_order_ids={"ORD-1004"}
    )
    assert ok is False
    assert err["error"] == "exchange_already_initiated"
    assert err["order_id"] == "ORD-1004"


def test_first_exchange_for_an_order_is_allowed():
    ok, err = check_exchange_allowed(
        {"order_id": "ORD-1001"}, exchanged_order_ids=set()
    )
    assert ok is True
    assert err is None

"""
tests/test_cache.py

Decision-Making Resolution Agent — TTL cache tests (in-memory backend).
Author: Kritarth Keshari

Only the in-memory TTLCache is exercised here (no Redis — conftest disables it),
because that is the backend that must always work even when Redis is down. The
cache's one safety-critical property is its TTL: a stale read must NOT be served
after it expires, because the agent must never act on out-of-date stock/order
state. We make time deterministic with monkeypatch instead of sleeping, so the
test is both fast and reliable.
"""

import cache
from cache import TTLCache, make_key


def test_make_key_is_order_independent():
    # Same args in a different dict order must map to the same cache entry.
    a = make_key("lookup_order", {"order_id": "ORD-1001", "x": 1})
    b = make_key("lookup_order", {"x": 1, "order_id": "ORD-1001"})
    assert a == b


def test_miss_then_set_then_hit():
    c = TTLCache(ttl_seconds=120)
    key = make_key("lookup_order", {"order_id": "ORD-1001"})

    assert c.get(key) is None          # cold -> miss
    c.set(key, {"status": "success"})
    assert c.get(key) == {"status": "success"}  # warm -> hit

    assert c.hits == 1
    assert c.misses == 1


def test_entry_expires_after_its_ttl(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(cache.time, "time", lambda: clock["now"])

    c = TTLCache(ttl_seconds=120)
    key = make_key("check_inventory", {"item_id": "ITM-TSHIRT"})
    c.set(key, {"stock_count": 7})

    # Still inside the window -> hit.
    clock["now"] = 1000.0 + 119
    assert c.get(key) == {"stock_count": 7}

    # Past the TTL -> the stale entry must be dropped and read as a miss.
    clock["now"] = 1000.0 + 121
    assert c.get(key) is None


def test_clear_empties_and_resets_counters():
    c = TTLCache(ttl_seconds=120)
    key = make_key("lookup_order", {"order_id": "ORD-1001"})
    c.set(key, {"status": "success"})
    c.get(key)          # produce a hit
    c.get("nope")       # produce a miss

    c.clear()

    assert c.get(key) is None
    assert c.hits == 0        # clear resets counters...
    assert c.misses == 1      # ...and this is the fresh miss we just caused


def test_stats_reports_memory_backend_shape():
    c = TTLCache(ttl_seconds=120)
    stats = c.stats()
    assert stats["backend"] == "memory"
    assert stats["ttl_seconds"] == 120
    for field in ("hits", "misses", "hit_rate", "live_entries"):
        assert field in stats

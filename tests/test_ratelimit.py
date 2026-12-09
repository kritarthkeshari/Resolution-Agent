"""
tests/test_ratelimit.py

Decision-Making Resolution Agent — rate-limiter tests (in-memory backend).
Author: Kritarth Keshari

RateLimiter(client=None) forces the in-memory backend, so these tests need no
Redis and open no sockets. We pin the clock with monkeypatch so the fixed-window
behaviour (and the window rollover) is fully deterministic rather than depending
on wall-clock timing.
"""

import ratelimit
from ratelimit import RateLimiter


def _freeze(monkeypatch, value):
    """Pin ratelimit's clock to a fixed value we control."""
    clock = {"now": value}
    monkeypatch.setattr(ratelimit.time, "time", lambda: clock["now"])
    return clock


def test_memory_backend_is_selected_when_client_is_none():
    rl = RateLimiter(limit=5, window_s=60, client=None)
    assert rl.backend == "memory"
    assert rl.enabled is True


def test_requests_up_to_the_limit_are_allowed_then_blocked(monkeypatch):
    _freeze(monkeypatch, 1000.0)
    rl = RateLimiter(limit=3, window_s=60, client=None)

    d1 = rl.check("client-a")
    d2 = rl.check("client-a")
    d3 = rl.check("client-a")
    d4 = rl.check("client-a")

    assert [d1.allowed, d2.allowed, d3.allowed] == [True, True, True]
    assert d4.allowed is False               # 4th request over the limit of 3
    assert d3.remaining == 0
    assert d4.retry_after >= 1


def test_separate_clients_have_independent_counters(monkeypatch):
    _freeze(monkeypatch, 1000.0)
    rl = RateLimiter(limit=1, window_s=60, client=None)

    assert rl.check("client-a").allowed is True
    assert rl.check("client-b").allowed is True   # different client, own budget
    assert rl.check("client-a").allowed is False  # client-a already spent its 1


def test_counter_resets_in_the_next_window(monkeypatch):
    clock = _freeze(monkeypatch, 1000.0)
    rl = RateLimiter(limit=2, window_s=60, client=None)

    assert rl.check("client-a").allowed is True
    assert rl.check("client-a").allowed is True
    assert rl.check("client-a").allowed is False  # limit hit in this window

    # Jump into the next 60s window -> a fresh counter starts.
    clock["now"] = 1000.0 + 61
    assert rl.check("client-a").allowed is True


def test_limit_of_zero_disables_the_limiter(monkeypatch):
    _freeze(monkeypatch, 1000.0)
    rl = RateLimiter(limit=0, window_s=60, client=None)

    assert rl.enabled is False
    # Everything is allowed when the limiter is off.
    for _ in range(50):
        assert rl.check("client-a").allowed is True


def test_reset_clears_a_clients_counter(monkeypatch):
    _freeze(monkeypatch, 1000.0)
    rl = RateLimiter(limit=1, window_s=60, client=None)

    assert rl.check("client-a").allowed is True
    assert rl.check("client-a").allowed is False
    rl.reset("client-a")
    assert rl.check("client-a").allowed is True   # budget restored after reset

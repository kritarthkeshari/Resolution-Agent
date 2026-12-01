"""
cache.py — AI optimization 4: in-memory caching with TTL

Decision-Making Resolution Agent
A tiny time-to-live (TTL) cache for READ-ONLY tool calls.

Author: Kritarth Keshari

WHY THIS EXISTS:
lookup_order and check_inventory are read-only database/warehouse queries. In a
single resolution the model may ask for the same order or item more than once
(e.g. re-reading the order before refunding), and across requests many
customers hit the same popular items. Re-running the query every time is wasted
work. Caching the result for a short window serves the second and later calls
instantly, straight from memory.

WHY A SHORT TTL (<= 120s):
Stock levels and order state change, so a stale cache is dangerous — we must
never refund/exchange on old data. A short TTL (here 120s, the agreed maximum)
keeps reads fresh while still absorbing bursts of repeat calls. Every entry
carries its own expiry; once it passes, the next read misses and re-queries.

ONLY READ-ONLY TOOLS ARE CACHED. process_refund (moves money) and
notify_customer (sends an email) are side-effecting actions and must run every
single time — they are never cached (see dispatcher.READ_ONLY_TOOLS).

PRODUCTION NOTE (Redis):
This is a process-local dict cache: simple, dependency-free, perfect for one
process. In production with many agent workers you would swap this class for
Redis (or Memcached) so all workers share one cache and the TTL is enforced by
the cache server — the call sites below would not change, only the backend.
"""

import json
import threading
import time

# Agreed maximum cache lifetime for an entry, in seconds.
DEFAULT_TTL_SECONDS = 120


def make_key(tool_name, tool_args):
    """Build a stable cache key from a tool name and its arguments.

    Arguments are serialized with sorted keys so that {"a":1,"b":2} and
    {"b":2,"a":1} map to the same entry.
    """
    return f"{tool_name}:{json.dumps(tool_args, sort_keys=True, default=str)}"


class TTLCache:
    """A minimal thread-safe in-memory cache where each entry expires.

    Thread-safe because the agent runs tool calls in parallel (optimization 3),
    so several threads may read/write the cache at once.
    """

    def __init__(self, ttl_seconds=DEFAULT_TTL_SECONDS):
        self._ttl = ttl_seconds
        self._store = {}          # key -> (value, expiry_timestamp)
        self._lock = threading.Lock()
        self.hits = 0             # counters, handy for measuring the win
        self.misses = 0

    def get(self, key):
        """Return the cached value for `key`, or None if absent/expired.

        An expired entry is evicted on access (lazy expiration).
        """
        now = time.time()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            value, expiry = entry
            if now >= expiry:
                # Expired -> drop it and count as a miss.
                del self._store[key]
                self.misses += 1
                return None
            self.hits += 1
            return value

    def set(self, key, value):
        """Store `value` under `key` with a fresh expiry = now + ttl."""
        with self._lock:
            self._store[key] = (value, time.time() + self._ttl)

    def clear(self):
        """Empty the cache and reset the hit/miss counters."""
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0

    def stats(self):
        """Return a snapshot of cache effectiveness."""
        total = self.hits + self.misses
        with self._lock:
            size = len(self._store)
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "live_entries": size,
            "ttl_seconds": self._ttl,
        }


if __name__ == "__main__":
    # Demonstrate a hit, a miss, and expiry.
    c = TTLCache(ttl_seconds=1)
    k = make_key("lookup_order", {"order_id": "ORD-1001"})

    print("first get (miss):", c.get(k))
    c.set(k, {"status": "success", "order_id": "ORD-1001"})
    print("second get (hit):", c.get(k))

    time.sleep(1.1)
    print("after TTL (miss):", c.get(k))
    print("stats:", c.stats())

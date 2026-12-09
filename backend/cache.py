"""
cache.py — AI optimization 4: caching with TTL (Redis-backed, in-memory fallback)

Decision-Making Resolution Agent
A time-to-live (TTL) cache for READ-ONLY tool calls, with two interchangeable
backends behind one interface.

Author: Kritarth Keshari

WHY THIS EXISTS:
lookup_order and check_inventory are read-only database/warehouse queries. In a
single resolution the model may ask for the same order or item more than once
(e.g. re-reading the order before refunding), and across requests many
customers hit the same popular items. Re-running the query every time is wasted
work. Caching the result for a short window serves the second and later calls
instantly, straight from the cache.

WHY A SHORT TTL (<= 120s):
Stock levels and order state change, so a stale cache is dangerous — we must
never refund/exchange on old data. A short TTL (here 120s, the agreed maximum)
keeps reads fresh while still absorbing bursts of repeat calls. Once an entry's
TTL passes, the next read misses and re-queries.

ONLY READ-ONLY TOOLS ARE CACHED. process_refund (moves money),
initiate_exchange / request_return (write rows) and notify_customer (sends an
email) are side-effecting actions and must run every single time — they are
never cached (see dispatcher.READ_ONLY_TOOLS).

TWO BACKENDS, ONE INTERFACE:
  * TTLCache  — a process-local dict cache: simple, dependency-free, perfect for
    one process. Expiry is tracked per entry in Python.
  * RedisCache — a SHARED cache backed by a Redis server. Every agent worker
    reads and writes the same cache and the TTL is enforced by Redis itself
    (SET ... EX ttl). This is the production-grade backend: a burst of identical
    reads across many workers collapses to a single database query.

Both expose the same get / set / clear / stats methods and the same hit/miss
counters, so the call sites (dispatcher.py) never change — only the backend.
`get_cache()` picks the backend: it uses Redis when REDIS_URL points at a
reachable server and the redis package is installed, and otherwise falls back to
the in-memory TTLCache. So Redis is an optimization, never a hard dependency —
the agent runs identically (just without a shared cache) when Redis is down.
"""

import json
import os
import re
import threading
import time

from log import get_logger

_logger = get_logger("cache")

# Agreed maximum cache lifetime for an entry, in seconds.
DEFAULT_TTL_SECONDS = 120

# Where the shared Redis cache lives. Matches the docker-compose `redis` service,
# so no env var is needed locally. Set REDIS_URL to point elsewhere, or to an
# empty string / "disabled" to force the in-memory backend (handy for tests).
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/0"
REDIS_URL = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

# Namespace every key this app writes to Redis, so clear() and the live-entry
# count only ever touch our own keys and never another tenant's data.
REDIS_NAMESPACE = "resolution:cache:"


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
            "backend": "memory",
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "live_entries": size,
            "ttl_seconds": self._ttl,
        }


class RedisCache:
    """A shared TTL cache backed by Redis, drop-in compatible with TTLCache.

    Same interface (get / set / clear / stats, plus hits/misses counters) so the
    dispatcher cannot tell which backend it is talking to. Differences from the
    in-memory cache:

      * Entries live in Redis, so every process/worker shares one cache.
      * TTL is enforced by Redis via `SET ... EX ttl` — no Python-side expiry
        bookkeeping, and an entry vanishes server-side the instant it expires.
      * Values are JSON-encoded on the way in and decoded on the way out (tool
        results are plain JSON-serializable dicts, the same shape the agent
        already sends to the model).

    The redis-py client is thread-safe (it uses an internal connection pool), so
    this is safe under the parallel tool execution in agent.py. The hit/miss
    counters are kept process-local (lock-guarded) to exactly match TTLCache's
    contract — in particular app.py detects a cache hit by watching `hits` rise.
    """

    def __init__(self, client, ttl_seconds=DEFAULT_TTL_SECONDS,
                 namespace=REDIS_NAMESPACE):
        self._client = client
        self._ttl = ttl_seconds
        self._ns = namespace
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def _full(self, key):
        """Namespace a caller-supplied key before it touches Redis."""
        return self._ns + key

    def get(self, key):
        """Return the cached value for `key`, or None if absent/expired.

        Redis drops expired keys itself, so an expiry simply reads back as a
        miss here — there is nothing to evict by hand.
        """
        raw = self._client.get(self._full(key))
        if raw is None:
            with self._lock:
                self.misses += 1
            return None
        with self._lock:
            self.hits += 1
        return json.loads(raw)

    def set(self, key, value):
        """Store `value` under `key` with a Redis-enforced TTL of `ttl` seconds."""
        self._client.set(self._full(key), json.dumps(value), ex=self._ttl)

    def clear(self):
        """Delete only this app's cache keys and reset the hit/miss counters.

        Scans for the namespaced keys and deletes them in batches, so other data
        living in the same Redis database is never touched.
        """
        batch = []
        for full_key in self._client.scan_iter(match=self._ns + "*", count=500):
            batch.append(full_key)
            if len(batch) >= 500:
                self._client.delete(*batch)
                batch = []
        if batch:
            self._client.delete(*batch)
        with self._lock:
            self.hits = 0
            self.misses = 0

    def stats(self):
        """Return a snapshot of cache effectiveness (live_entries via a scan)."""
        total = self.hits + self.misses
        live = sum(1 for _ in self._client.scan_iter(match=self._ns + "*", count=500))
        return {
            "backend": "redis",
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "live_entries": live,
            "ttl_seconds": self._ttl,
        }


def connect_redis(purpose="cache"):
    """Return a connected redis client for REDIS_URL, or None if unavailable.

    Shared by the cache (below) and the rate limiter (ratelimit.py). Any problem
    — REDIS_URL disabled, package missing, server down, bad URL — returns None
    with a one-line notice on stderr, so each caller can fall back to its
    in-memory backend. Redis is an optimization, never a hard dependency.
    """
    url = (REDIS_URL or "").strip()
    if url.lower() in ("", "disabled", "none", "off"):
        return None

    try:
        import redis  # imported lazily so the package is optional
    except ImportError:
        _logger.warning("redis_fallback_memory", purpose=purpose,
                        cause="redis package not installed")
        return None

    try:
        # decode_responses=True so GET returns str (we json.loads it ourselves).
        # Short timeouts so a missing server fails fast into the fallback rather
        # than hanging the first request.
        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        client.ping()  # verify reachability up front
    except Exception as exc:  # noqa: BLE001 - any failure -> safe fallback
        _logger.warning("redis_fallback_memory", purpose=purpose,
                        redis=_safe_url(url), exc_type=type(exc).__name__)
        return None

    _logger.info("redis_connected", purpose=purpose, redis=_safe_url(url))
    return client


def _safe_url(url):
    """Drop any password from a redis:// URL before it is logged."""
    return re.sub(r"//[^@/]*@", "//***@", url)


def get_cache(ttl_seconds=DEFAULT_TTL_SECONDS):
    """Return the best available cache backend for this process.

    RedisCache when connect_redis() succeeds, otherwise the in-memory TTLCache.
    The cache must never stop the agent from running, so every Redis problem
    degrades to the in-memory backend.
    """
    client = connect_redis("cache")
    if client is None:
        return TTLCache(ttl_seconds)
    return RedisCache(client, ttl_seconds)


if __name__ == "__main__":
    # Demonstrate a hit, a miss, and expiry against whichever backend is live.
    # With Redis up (docker compose up -d) this exercises RedisCache; otherwise
    # it transparently exercises the in-memory TTLCache.
    c = get_cache(ttl_seconds=1)
    c.clear()
    k = make_key("lookup_order", {"order_id": "ORD-1001"})

    print("first get (miss):", c.get(k))
    c.set(k, {"status": "success", "order_id": "ORD-1001"})
    print("second get (hit):", c.get(k))

    time.sleep(1.1)
    print("after TTL (miss):", c.get(k))
    print("stats:", c.stats())

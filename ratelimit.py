"""
ratelimit.py — inbound rate limiting for the Resolution API

Decision-Making Resolution Agent
Author: Kritarth Keshari

WHY THIS EXISTS
---------------
Every POST /api/resolve can drive several model calls and database writes. A
single client firing requests in a loop (a bug, a bot, an impatient user) could
burn the shared Anthropic quota and DB connections for everyone. This module
caps how many resolutions one client may start per time window; the excess gets
HTTP 429 with a Retry-After header instead of reaching the agent.

(This is the INBOUND direction. The OUTBOUND direction — respecting Anthropic's
own limits — is handled in agent.py by the SDK's backoff-and-retry.)

ALGORITHM: FIXED WINDOW
-----------------------
Time is cut into windows of `window_s` seconds. Each (client, window) pair gets
one counter; a request increments it and is allowed while the count is <= limit.
When the window rolls over, a fresh counter starts. It is the simplest correct
limiter: O(1) per request, one key per client. Its known trade-off is that a
client can squeeze up to 2x limit across a window boundary; a sliding-window or
token-bucket limiter smooths that out if it ever matters.

BACKENDS (same graceful-fallback pattern as cache.py)
------------------------------------------------------
* Redis  — counters live in the shared Redis, so the limit holds across every
  worker process. INCR + EXPIRE run in one MULTI/EXEC transaction, so concurrent
  requests can never both read "9" and both slip through as the 10th.
* Memory — a lock-guarded dict, used when Redis is unavailable at startup, and
  per request if Redis errors mid-flight. Limits then hold per process rather
  than globally: degraded, but still protective.

CONFIGURATION (environment)
---------------------------
    RATE_LIMIT_REQUESTS   requests allowed per window per client (10; 0 = off)
    RATE_LIMIT_WINDOW_S   window length in seconds (60)
"""

import math
import os
import sys
import threading
import time
from dataclasses import dataclass

from cache import connect_redis

DEFAULT_LIMIT = int(os.environ.get("RATE_LIMIT_REQUESTS", "10"))
DEFAULT_WINDOW_S = int(os.environ.get("RATE_LIMIT_WINDOW_S", "60"))

# Namespaced like the cache keys so nothing else in Redis is ever touched.
REDIS_NAMESPACE = "resolution:ratelimit:"


@dataclass
class Decision:
    """The outcome of one rate-limit check."""

    allowed: bool
    limit: int
    remaining: int      # requests left in the current window
    retry_after: int    # seconds until the window resets (meaningful when blocked)


class RateLimiter:
    """Fixed-window limiter: Redis-backed when available, in-memory otherwise."""

    def __init__(self, limit=DEFAULT_LIMIT, window_s=DEFAULT_WINDOW_S, client="auto"):
        self.limit = limit
        self.window_s = window_s
        # client="auto" -> connect to REDIS_URL; None -> force in-memory.
        self._redis = connect_redis("ratelimit") if client == "auto" else client
        self._lock = threading.Lock()
        self._counts = {}  # (identity, window_index) -> count  (memory backend)

    @property
    def backend(self):
        return "redis" if self._redis is not None else "memory"

    @property
    def enabled(self):
        return self.limit > 0

    def _count_redis(self, identity, window_index):
        key = f"{REDIS_NAMESPACE}{identity}:{window_index}"
        pipe = self._redis.pipeline(transaction=True)
        pipe.incr(key)
        # +1s of slack so the key never expires a hair before its window ends.
        pipe.expire(key, self.window_s + 1)
        count, _ = pipe.execute()
        return int(count)

    def _count_memory(self, identity, window_index):
        with self._lock:
            # Lazy pruning: drop counters from windows that have already ended.
            for k in [k for k in self._counts if k[1] < window_index]:
                del self._counts[k]
            key = (identity, window_index)
            self._counts[key] = self._counts.get(key, 0) + 1
            return self._counts[key]

    def check(self, identity):
        """Count one request from `identity` and decide whether to allow it."""
        if not self.enabled:
            return Decision(True, self.limit, self.limit, 0)

        now = time.time()
        window_index = int(now // self.window_s)
        retry_after = max(1, math.ceil((window_index + 1) * self.window_s - now))

        count = None
        if self._redis is not None:
            try:
                count = self._count_redis(identity, window_index)
            except Exception as exc:  # noqa: BLE001 - degrade, never fail the request
                print(
                    f"[ratelimit] Redis error ({type(exc).__name__}) - counting "
                    f"in memory for this request.",
                    file=sys.stderr,
                )
        if count is None:
            count = self._count_memory(identity, window_index)

        return Decision(
            allowed=count <= self.limit,
            limit=self.limit,
            remaining=max(0, self.limit - count),
            retry_after=retry_after,
        )

    def reset(self, identity=None):
        """Clear counters (all, or one identity's). For tests and demos."""
        with self._lock:
            self._counts = {
                k: v for k, v in self._counts.items()
                if identity is not None and k[0] != identity
            }
        if self._redis is not None:
            pattern = REDIS_NAMESPACE + (f"{identity}:*" if identity else "*")
            keys = list(self._redis.scan_iter(match=pattern, count=500))
            if keys:
                self._redis.delete(*keys)


if __name__ == "__main__":
    rl = RateLimiter(limit=3, window_s=5)
    rl.reset("demo-client")
    print(f"backend={rl.backend}  limit=3 per 5s")
    for i in range(1, 6):
        d = rl.check("demo-client")
        print(f"  request {i}: allowed={d.allowed} remaining={d.remaining} "
              f"retry_after={d.retry_after}s")
    rl.reset("demo-client")

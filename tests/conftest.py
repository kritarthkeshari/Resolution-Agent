"""
tests/conftest.py

Decision-Making Resolution Agent — shared test configuration.
Author: Kritarth Keshari

This file is imported by pytest BEFORE any test module, so it is the right
place to make the whole suite hermetic (self-contained, no external services).

We force the Redis-backed code paths off: cache.py and ratelimit.py read
REDIS_URL at import time and fall back to their in-memory backends when it is
"disabled". Setting it here means the unit tests never open a network socket,
never need a running Redis, and run identically on every machine and in CI.

`setdefault` is used so that if someone really does want to point the tests at a
live Redis (REDIS_URL already set in the environment), we leave their choice
alone.
"""

import os

os.environ.setdefault("REDIS_URL", "disabled")

"""
scripts/smoke_test.py — end-to-end check of a RUNNING Resolution Agent.

Decision-Making Resolution Agent
Author: Kritarth Keshari

Used by CI after `docker compose up`, and handy after any deployment:

    python scripts/smoke_test.py                       # http://localhost:8080
    python scripts/smoke_test.py https://my-server.com

It needs no API key: it drives "demo" mode, which still runs the REAL pipeline
(guardrails -> dispatcher -> PostgreSQL, with the Redis cache), so a pass proves
the UI, the API, the database and the seed data are all wired up correctly.
Standard library only, so it runs anywhere Python does. Exit code 0 = healthy.
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
failures = []


def check(label, condition, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(label)


def request(path, body=None, timeout=30):
    """Return (status, text). POSTs JSON when body is given."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def wait_until_up(seconds=60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if request("/api/meta", timeout=5)[0] == 200:
                return True
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(2)
    return False


def main():
    print(f"Smoke testing {BASE}")
    if not wait_until_up():
        print("  [FAIL] app did not answer /api/meta within 60s")
        sys.exit(1)

    status, html = request("/")
    check("UI is served at /", status == 200 and 'id="root"' in html, f"status {status}")

    status, text = request("/api/meta")
    meta = json.loads(text) if status == 200 else {}
    check("/api/meta returns the seeded orders", len(meta.get("orders", [])) >= 4, text[:200])

    # Full demo resolution: ORD-1002 is eligible but out of stock -> refund.
    status, text = request("/api/resolve", {"message": "My order ORD-1002 came broken, please help.",
                                            "mode": "demo"}, timeout=60)
    events = [json.loads(line) for line in text.splitlines() if line.strip()] if status == 200 else []
    types = [e.get("type") for e in events]
    tools = [e.get("name") or e.get("tool") for e in events if e.get("type") == "tool"]
    check("resolution stream completed", "done" in types and "final" in types, f"status {status}: {text[:200]}")
    check("resolution had no errors", "error" not in types, str([e for e in events if e.get("type") == "error"]))
    check("database lookup ran (lookup_order)", "lookup_order" in tools, str(tools))
    check("refund branch taken (process_refund)", "process_refund" in tools, str(tools))

    status, _ = request("/api/resolve", {"message": ""})
    check("invalid input is rejected with 422", status == 422, f"status {status}")

    print(f"\n{'SMOKE TEST PASSED' if not failures else f'SMOKE TEST FAILED: {len(failures)} check(s)'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

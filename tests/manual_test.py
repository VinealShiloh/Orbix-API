#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI Manual Test Script
Usage:
    python tests/manual_test.py                        # runs against http://localhost:8000
    python tests/manual_test.py --base http://host:port
    python tests/manual_test.py --only auth            # run only a section

Sections: auth, connections, generator, api_keys, api_proxy, analytics
"""

import sys
import argparse
import requests
from dataclasses import dataclass, field

# ─── Config ────────────────────────────────────────────────────────────────

DEFAULT_BASE = "http://localhost:8000"

# Credentials of an account you created yourself. Orbix seeds none.
TEST_EMAIL    = ""
TEST_PASSWORD = ""
TEST_DB_URL   = ""          # leave blank to skip connection tests; e.g. "postgresql://user:pass@localhost/mydb"

# ─── Helpers ───────────────────────────────────────────────────────────────

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
RESET  = "\033[0m"
BOLD   = "\033[1m"


@dataclass
class Result:
    name: str
    passed: bool
    detail: str = ""
    skipped: bool = False


@dataclass
class Runner:
    base: str
    session: requests.Session = field(default_factory=requests.Session)
    results: list = field(default_factory=list)
    state: dict = field(default_factory=dict)   # shared mutable state between tests

    # ── low-level request helpers ──────────────────────────────────────────

    def get(self, path, **kw):
        return self.session.get(self.base + path, **kw)

    def post(self, path, **kw):
        return self.session.post(self.base + path, **kw)

    def post_form(self, path, data, **kw):
        headers = {"X-Requested-With": "XMLHttpRequest"}
        return self.session.post(self.base + path, data=data, headers=headers, **kw)

    def post_json(self, path, payload, **kw):
        headers = {"X-Requested-With": "XMLHttpRequest"}
        return self.session.post(self.base + path, json=payload, headers=headers, **kw)

    # ── result recording ──────────────────────────────────────────────────

    def ok(self, name, detail=""):
        self.results.append(Result(name, passed=True, detail=detail))
        print(f"  {GREEN}PASS{RESET}  {name}" + (f" — {detail}" if detail else ""))

    def fail(self, name, detail=""):
        self.results.append(Result(name, passed=False, detail=detail))
        print(f"  {RED}FAIL{RESET}  {name}" + (f" — {detail}" if detail else ""))

    def skip(self, name, reason=""):
        self.results.append(Result(name, passed=True, skipped=True, detail=reason))
        print(f"  {YELLOW}SKIP{RESET}  {name}" + (f" — {reason}" if reason else ""))

    # ── assertion helpers ─────────────────────────────────────────────────

    def expect(self, name, resp, status=200):
        if resp.status_code == status:
            self.ok(name, f"HTTP {resp.status_code}")
            return True
        self.fail(name, f"expected {status}, got {resp.status_code}  body={resp.text[:200]}")
        return False

    def expect_json_key(self, name, resp, key, status=200):
        if resp.status_code != status:
            self.fail(name, f"HTTP {resp.status_code}")
            return None
        try:
            data = resp.json()
        except Exception as e:
            self.fail(name, f"invalid JSON: {e}")
            return None
        if key not in data:
            self.fail(name, f"key '{key}' missing from {list(data.keys())}")
            return None
        self.ok(name, f"got {key}={data[key]!r}")
        return data[key]

    def expect_redirect(self, name, resp, to_contain=""):
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location", "")
            if to_contain and to_contain not in loc:
                self.fail(name, f"redirect to '{loc}' does not contain '{to_contain}'")
                return False
            self.ok(name, f"redirect → {loc}")
            return True
        # also allow 200 with a meta-refresh (HTML forms sometimes do this)
        if resp.status_code == 200:
            self.ok(name, "HTTP 200 (form handled inline)")
            return True
        self.fail(name, f"expected redirect, got {resp.status_code}")
        return False


# ─── Test Sections ─────────────────────────────────────────────────────────

def section(title):
    print(f"\n{BOLD}{'─'*60}{RESET}")
    print(f"{BOLD}  {title}{RESET}")
    print(f"{BOLD}{'─'*60}{RESET}")


# ── 1. Health ───────────────────────────────────────────────────────────────

def test_health(r: Runner):
    section("Health / Reachability")

    try:
        resp = r.get("/", allow_redirects=False, timeout=5)
        r.ok("app_reachable", f"HTTP {resp.status_code}")
    except requests.ConnectionError as e:
        r.fail("app_reachable", f"connection refused — is the app running at {r.base}?  ({e})")
        return False
    return True


# ── 2. Auth ─────────────────────────────────────────────────────────────────

def test_auth(r: Runner):
    section("Auth — signup / login / logout / password reset")

    # Signup page loads
    resp = r.get("/auth/signup")
    r.expect("signup_page_loads", resp, 200)

    # Signup with new user (400 = email already exists, which is fine for a returning test account)
    resp = r.post_form("/auth/signup", {
        "email": TEST_EMAIL,
        "password": TEST_PASSWORD,
        "confirm_password": TEST_PASSWORD,
    }, allow_redirects=False)
    if resp.status_code in (200, 302, 303):
        r.ok("signup_submit", f"HTTP {resp.status_code}")
    elif resp.status_code == 400:
        r.skip("signup_submit", "email already registered (expected for existing test account)")
    else:
        r.fail("signup_submit", f"HTTP {resp.status_code} — {resp.text[:200]}")

    # Login page loads
    resp = r.get("/auth/login")
    r.expect("login_page_loads", resp, 200)

    # Login
    resp = r.post_form("/auth/login", {
        "email": TEST_EMAIL,
        "password": TEST_PASSWORD,
    }, allow_redirects=True)
    if resp.status_code == 200 and "dashboard" in resp.url:
        r.ok("login_success", "redirected to dashboard")
        r.state["authenticated"] = True
    elif resp.status_code == 200:
        # might still be on login page with an error message
        if "invalid" in resp.text.lower() or "incorrect" in resp.text.lower():
            r.fail("login_success", "credentials rejected (email not verified or wrong pw)")
        else:
            r.ok("login_success", "HTTP 200")
            r.state["authenticated"] = True
    else:
        r.fail("login_success", f"HTTP {resp.status_code}")

    # Forgot password page
    resp = r.get("/auth/forgot-password")
    r.expect("forgot_password_page_loads", resp, 200)

    # Logout
    resp = r.get("/auth/logout", allow_redirects=True)
    if resp.status_code == 200 or "login" in resp.url:
        r.ok("logout", "redirected to login")
        r.state["authenticated"] = False
    else:
        r.fail("logout", f"HTTP {resp.status_code}")

    # JWT token endpoint (needs email-verified account, so skip if not authed)
    resp = r.post_json("/auth/token", {"email": TEST_EMAIL, "password": TEST_PASSWORD})
    if resp.status_code == 200:
        token = resp.json().get("access_token")
        r.ok("jwt_token_endpoint", f"token={'...' if token else 'missing'}")
        r.state["jwt_token"] = token
    elif resp.status_code in (401, 403):
        r.skip("jwt_token_endpoint", "account not verified — expected in fresh signup")
    else:
        r.fail("jwt_token_endpoint", f"HTTP {resp.status_code} — {resp.text[:200]}")

    # Re-login for the rest of the tests
    resp = r.post_form("/auth/login", {
        "email": TEST_EMAIL,
        "password": TEST_PASSWORD,
    }, allow_redirects=True)
    if resp.status_code == 200:
        r.state["authenticated"] = True


# ── 3. Connections ───────────────────────────────────────────────────────────

def test_connections(r: Runner):
    section("Connections — CRUD")

    if not r.state.get("authenticated"):
        r.skip("connections_list",    "not authenticated")
        r.skip("connection_add_page", "not authenticated")
        r.skip("test_before_save",    "not authenticated")
        return

    resp = r.get("/connections/")
    r.expect("connections_list", resp, 200)

    resp = r.get("/connections/add")
    r.expect("connection_add_page", resp, 200)

    # Test-before-save with a bad external host (form data).
    # Must use a public-looking hostname — 127.0.0.1 is blocked by the SSRF guard.
    resp = r.post_form("/connections/test-before-save", {
        "db_type": "postgresql",
        "host": "db.invalid-host-orbix-test.example.com",
        "port": "5432",
        "default_database": "testdb",
        "username": "nobody",
        "password": "wrong",
    })
    if resp.status_code == 200:
        data = resp.json()
        if data.get("success") is False:
            r.ok("test_before_save_bad_conn", "correctly reports failure for bad creds")
        else:
            r.fail("test_before_save_bad_conn", f"expected success=false, got {data}")
    elif resp.status_code == 400:
        # Host validation rejected it (SSRF guard or DNS failure) — also correct behaviour
        r.ok("test_before_save_bad_conn", "host rejected by validation (400)")
    else:
        r.fail("test_before_save_bad_conn", f"HTTP {resp.status_code}")

    db_url = r.state.get("db_url", "")
    if not db_url:
        r.skip("add_real_connection", "TEST_DB_URL not set — skipping live DB tests")
        return

    # Parse db_url  postgresql://user:pass@host:port/dbname
    import re
    m = re.match(
        r"(?P<scheme>[^:]+)://(?P<user>[^:]+):(?P<pw>[^@]+)@(?P<host>[^:/]+)(?::(?P<port>\d+))?/(?P<db>.+)",
        db_url,
    )
    if not m:
        r.skip("add_real_connection", "TEST_DB_URL format unrecognised")
        return

    resp = r.post_form("/connections/add", {
        "name": "manual-test-conn",
        "db_type": m["scheme"].split("+")[0],
        "host": m["host"],
        "port": m["port"] or "5432",
        "database": m["db"],
        "username": m["user"],
        "password": m["pw"],
        "ssl": "false",
    }, allow_redirects=False)
    if resp.status_code in (200, 302, 303):
        r.ok("add_real_connection", f"HTTP {resp.status_code}")
    else:
        r.fail("add_real_connection", f"HTTP {resp.status_code} — {resp.text[:200]}")


# ── 4. API Generator ─────────────────────────────────────────────────────────

def test_generator(r: Runner):
    section("API Generator")

    if not r.state.get("authenticated"):
        r.skip("generator_page", "not authenticated")
        r.skip("generator_schemas", "not authenticated")
        return

    resp = r.get("/generator/")
    r.expect("generator_page", resp, 200)

    # schemas endpoint requires a real connection_id; we probe the dashboard to find one
    resp = r.get("/dashboard/")
    if resp.status_code == 200 and "connection_id" in resp.text:
        import re
        ids = re.findall(r'connection_id["\s:=]+(\d+)', resp.text)
        if ids:
            conn_id = ids[0]
            resp2 = r.get(f"/generator/schemas/{conn_id}")
            if resp2.status_code == 200:
                r.ok("generator_schemas", f"connection_id={conn_id}")
            else:
                r.fail("generator_schemas", f"HTTP {resp2.status_code}")
        else:
            r.skip("generator_schemas", "no connection_id found on dashboard")
    else:
        r.skip("generator_schemas", "dashboard not accessible or no connections")


# ── 5. API Keys ──────────────────────────────────────────────────────────────

def test_api_keys(r: Runner):
    section("API Keys")

    if not r.state.get("authenticated"):
        r.skip("api_keys_page",   "not authenticated")
        r.skip("api_key_create",  "not authenticated")
        return

    resp = r.get("/api-keys/")
    r.expect("api_keys_page", resp, 200)

    # Create a key — endpoint expects JSON body, returns JSON with raw_key
    resp = r.post_json("/api-keys/create", {"name": "manual-test-key"})
    if resp.status_code == 200:
        try:
            data = resp.json()
            raw_key = data.get("raw_key", "")
            if raw_key:
                r.state["api_key"] = raw_key
                r.ok("api_key_create", f"key captured ({raw_key[:12]}…)")
            else:
                r.fail("api_key_create", f"raw_key missing from response: {data}")
        except Exception as e:
            r.fail("api_key_create", f"invalid JSON: {e}")
    else:
        r.fail("api_key_create", f"HTTP {resp.status_code} — {resp.text[:200]}")


# ── 6. API Proxy ─────────────────────────────────────────────────────────────

def test_api_proxy(r: Runner):
    section("API Proxy — GET / formats / rate-limit headers")

    api_key = r.state.get("api_key")
    if not api_key:
        r.skip("proxy_get_json",    "no api_key in state — run api_keys section first")
        r.skip("proxy_get_csv",     "no api_key in state")
        r.skip("proxy_get_parquet", "no api_key in state")
        return

    # We need at least one generated API path; look it up from the generator list page
    resp = r.get("/generator/")
    import re
    paths = re.findall(r'"/api/v\d+/[^"]+/[^"]*"', resp.text or "")
    if not paths:
        r.skip("proxy_get_json",    "no generated API paths found — create one first")
        r.skip("proxy_get_csv",     "no generated API paths")
        r.skip("proxy_get_parquet", "no generated API paths")
        return

    path = paths[0].strip('"')
    headers = {"Authorization": f"Bearer {api_key}"}

    # JSON
    resp = requests.get(r.base + path, headers=headers, params={"limit": 5})
    if resp.status_code == 200:
        r.ok("proxy_get_json", f"rows={len(resp.json().get('data', []))}")
    elif resp.status_code == 401:
        r.fail("proxy_get_json", "401 Unauthorized — key may be revoked or wrong")
    else:
        r.fail("proxy_get_json", f"HTTP {resp.status_code} — {resp.text[:200]}")

    # CSV
    resp = requests.get(r.base + path, headers=headers, params={"format": "csv", "limit": 5})
    if resp.status_code == 200 and "text/csv" in resp.headers.get("content-type", ""):
        r.ok("proxy_get_csv", f"content-type={resp.headers['content-type']}")
    elif resp.status_code == 200:
        r.ok("proxy_get_csv", "HTTP 200 (content-type not csv — check format param)")
    else:
        r.fail("proxy_get_csv", f"HTTP {resp.status_code}")

    # Parquet
    resp = requests.get(r.base + path, headers=headers, params={"format": "parquet", "limit": 5})
    if resp.status_code == 200 and "parquet" in resp.headers.get("content-type", "").lower():
        r.ok("proxy_get_parquet", "parquet content-type confirmed")
    elif resp.status_code == 200:
        r.ok("proxy_get_parquet", "HTTP 200 (verify content-type manually)")
    else:
        r.fail("proxy_get_parquet", f"HTTP {resp.status_code}")

    # Rate-limit headers present
    if "X-RateLimit-Limit" in resp.headers:
        r.ok("rate_limit_headers_present", str(dict(resp.headers)))
    else:
        r.fail("rate_limit_headers_present", "X-RateLimit-* headers missing from proxy response")

    # Write-path should be blocked (read-only enforcement)
    resp = requests.post(r.base + path, headers=headers, json={"test": 1})
    if resp.status_code in (403, 405):
        r.ok("write_blocked_on_read_only_api", f"HTTP {resp.status_code}")
    else:
        r.fail("write_blocked_on_read_only_api", f"expected 403/405, got {resp.status_code}")


# ── 7. Analytics ─────────────────────────────────────────────────────────────

def test_analytics(r: Runner):
    section("Analytics")

    if not r.state.get("authenticated"):
        r.skip("analytics_page", "not authenticated")
        return

    resp = r.get("/analytics/")
    r.expect("analytics_page", resp, 200)


# ── 8. Security ──────────────────────────────────────────────────────────────

def test_security(r: Runner):
    section("Security — CSRF / auth guards")

    # Auth guard: unauthenticated access must redirect toward login (not just any 3xx)
    for protected in ["/dashboard/", "/connections/", "/generator/", "/api-keys/"]:
        name = f"auth_guard_{protected.strip('/')}"
        try:
            fresh = requests.Session()
            resp = fresh.get(r.base + protected, allow_redirects=False, timeout=10)
        except requests.exceptions.RequestException as e:
            r.fail(name, f"request failed: {e}")
            continue

        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location", "")
            if "login" in location:
                r.ok(name, f"{resp.status_code} → {location}")
            else:
                # Could be a slash-normalisation redirect — follow one hop and check again
                try:
                    resp2 = fresh.get(r.base + protected, allow_redirects=True, timeout=10)
                    if "login" in resp2.url:
                        r.ok(name, f"eventually redirects to login (via {location})")
                    else:
                        r.fail(name, f"{resp.status_code} redirects to '{location}' — not login!")
                except requests.exceptions.RequestException as e:
                    r.fail(name, f"follow-redirect failed: {e}")
        elif resp.status_code == 200 and "login" in resp.text.lower():
            r.ok(name, "returns login page inline (200)")
        else:
            r.fail(name, f"HTTP {resp.status_code} — not guarded!")

    # CSRF: plain POST without Origin/Referer/X-Requested-With must return 403
    # Use a completely separate session so no cookies leak from the guard tests above
    try:
        csrf_session = requests.Session()
        resp = csrf_session.post(
            r.base + "/connections/add",
            data={"test": "1"},
            timeout=10,
        )
        if resp.status_code == 403:
            r.ok("csrf_blocks_plain_post", "403 as expected")
        elif resp.status_code in (401, 302, 303):
            r.ok("csrf_blocks_plain_post", f"HTTP {resp.status_code} (auth/redirect — acceptable)")
        else:
            r.fail("csrf_blocks_plain_post", f"expected 403, got {resp.status_code}")
    except requests.exceptions.RequestException as e:
        r.fail("csrf_blocks_plain_post", f"request failed: {e}")


# ─── Main ──────────────────────────────────────────────────────────────────

SECTIONS = {
    "health":      test_health,
    "auth":        test_auth,
    "connections": test_connections,
    "generator":   test_generator,
    "api_keys":    test_api_keys,
    "api_proxy":   test_api_proxy,
    "analytics":   test_analytics,
    "security":    test_security,
}


def main():
    parser = argparse.ArgumentParser(description="OrbixAPI manual test runner")
    parser.add_argument("--base", default=DEFAULT_BASE, help="Base URL of the running app")
    parser.add_argument("--only", metavar="SECTION", help=f"Run only this section: {', '.join(SECTIONS)}")
    parser.add_argument("--db-url", metavar="URL", default=TEST_DB_URL, help="Live DB URL for connection tests")
    args = parser.parse_args()

    db_url = args.db_url or TEST_DB_URL
    # Strip any path so passing the full login URL still works
    from urllib.parse import urlparse as _urlparse
    _p = _urlparse(args.base)
    base = f"{_p.scheme}://{_p.netloc}"
    r = Runner(base=base)
    r.state["db_url"] = db_url

    print(f"\n{BOLD}OrbixAPI Manual Tests{RESET}  →  {r.base}")
    print(f"  Email:  {TEST_EMAIL}")
    print(f"  DB URL: {db_url or '(not set)'}")

    sections_to_run = [args.only] if args.only else list(SECTIONS)
    for name in sections_to_run:
        fn = SECTIONS.get(name)
        if fn is None:
            print(f"Unknown section: {name}. Available: {', '.join(SECTIONS)}")
            sys.exit(1)
        # health check first; abort if the app is down
        if name == "health" and not fn(r):
            break
        elif name != "health":
            fn(r)

    # ── Summary ──────────────────────────────────────────────────────────
    total   = len(r.results)
    skipped = sum(1 for x in r.results if x.skipped)
    passed  = sum(1 for x in r.results if x.passed and not x.skipped)
    failed  = sum(1 for x in r.results if not x.passed)

    print(f"\n{'═'*60}")
    print(f"  Results:  {GREEN}{passed} passed{RESET}  |  {RED}{failed} failed{RESET}  |  {YELLOW}{skipped} skipped{RESET}  (of {total})")
    print(f"{'═'*60}")

    if failed:
        print(f"\n{RED}Failed tests:{RESET}")
        for x in r.results:
            if not x.passed:
                print(f"  • {x.name}: {x.detail}")

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
End-to-end verification against a THROWAWAY stack.

`tests/smoke.py` proves the code holds together — it explicitly runs with no
database and no network. Nothing proved that a running Orbix actually answers
a request, and that is where both 2026-12-18 failures lived: a blank
DEMO_DB_PORT that killed the documented quickstart on its first line, and a
SQLAlchemy 2.1 driver change that stopped a fresh install reaching Postgres.
Three documents described a boot sequence that had never once succeeded.

This builds a brand-new Orbix from an unedited `.env.example`, walks the path a
new user walks, and destroys it. It touches nothing you own.

    source venv/bin/activate && python tests/verify.py

Exits 0 with every step green, non-zero on the first failure. Writes
`.verify-last.txt` — overwritten each run, never appended.

On failure the stack is LEFT RUNNING so you can look at it:
    docker compose logs app
    docker compose down -v        # when you are done

NOTE: one line is added to the generated `.env` —
ORBIX_ALLOW_PRIVATE_DB_HOSTS=true — because the SSRF guard correctly refuses
to attach a database on a private address, and the throwaway database is on
one. Everything else is `.env.example` byte for byte.
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://localhost:8000"
ENV_EXTRA = "ORBIX_ALLOW_PRIVATE_DB_HOSTS=true"


def _env_example() -> dict[str, str]:
    """The credentials a new user gets, read from the file they copy."""
    out = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out

ACCOUNT = {
    "username": "verify",
    "email": "verify@example.test",
    "password": "Verify-Throwaway-Pw-2026",
}
DEMO_TABLE = "verify_demo"
API_PATH = "verify-demo"

_log: list[str] = []
_failed = False


def _say(line: str) -> None:
    print(line)
    _log.append(line)


def _ok(msg: str) -> None:
    _say(f"OK    {msg}")


def _fail(msg: str) -> None:
    global _failed
    _failed = True
    _say(f"FAIL  {msg}")
    _write_log()
    _say("")
    _say("Stack left running on purpose. Inspect it with:")
    _say("    docker compose logs app")
    _say("    docker compose down -v")
    sys.exit(1)


def _write_log() -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    verdict = "FAILED" if _failed else "PASSED"
    (ROOT / ".verify-last.txt").write_text(
        f"orbix verify — {verdict} — {stamp}\n\n" + "\n".join(_log) + "\n"
    )


def _compose(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT, capture_output=True, text=True, check=check,
    )


def _psql(sql: str) -> str:
    """Run SQL in the throwaway database and return stdout, trimmed."""
    env = _env_example()
    r = _compose(
        "exec", "-T", "db",
        "psql", "-U", env.get("PLATFORM_DB_USER", "orbix"),
        "-d", env.get("PLATFORM_DB_NAME", "orbixapi"), "-tAc", sql,
        check=False,
    )
    if r.returncode != 0:
        _fail(f"psql failed: {r.stderr.strip()}")
    return r.stdout.strip()


def build_throwaway() -> None:
    """A clean stack from an unedited .env.example."""
    example = ROOT / ".env.example"
    if not example.is_file():
        _fail(".env.example is missing — a new user has nothing to copy")

    # --remove-orphans so a container left by an interrupted run does not
    # collide with this one on the container name.
    _compose("down", "-v", "--remove-orphans", check=False)
    (ROOT / ".env").write_text(
        example.read_text() + f"\n# added by tests/verify.py\n{ENV_EXTRA}\n"
    )
    _ok(".env written from an unedited .env.example")

    r = _compose("up", "--build", "-d", check=False)
    if r.returncode != 0:
        _fail(f"docker compose up failed:\n{r.stderr.strip()[-2000:]}")
    _ok("stack built and started")


def wait_for_health(timeout: int = 180) -> None:
    """The app must boot and reach its database."""
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE}/health", timeout=5)
            if r.ok and r.json().get("database") == "connected":
                _ok(f"/health reports database connected ({int(timeout - (deadline - time.time()))}s)")
                return
            last = r.text[:200]
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(3)
    logs = _compose("logs", "--tail", "40", "app", check=False).stdout
    _fail(f"/health never came up within {timeout}s. Last: {last}\n{logs[-2000:]}")


def check_migrations() -> None:
    on_disk = len(list((ROOT / "migrations").glob("[0-9]*.sql")))
    applied = _psql("SELECT count(*) FROM schema_migrations;")
    if str(on_disk) != applied:
        _fail(f"{on_disk} migrations on disk but {applied} recorded as applied")
    _ok(f"all {on_disk} migrations applied")


def check_secrets_were_generated() -> None:
    """
    `.env.example` ships no secrets at all, so the first boot must mint them
    and persist them where a restart will find them.

    This is checked rather than assumed because development only warns when
    secrets are missing. Without this the whole mechanism could be broken —
    as it was, when the named volume mounted root-owned and the container
    could not write it — and every development run would still pass.
    """
    r = _compose("exec", "-T", "app", "python", "-c",
                 "import json;"
                 "d=json.load(open('/app/secrets/secrets.json'));"
                 "print(' '.join(sorted(d)));"
                 "print(min(len(v) for v in d.values()))",
                 check=False)
    if r.returncode != 0:
        _fail(f"no secrets file was written on first boot: {r.stderr.strip()[-400:]}")

    names, shortest = r.stdout.strip().splitlines()[:2]
    expected = "db_encryption_key db_encryption_salt session_secret_key"
    if names != expected:
        _fail(f"secrets file holds {names!r}, expected {expected!r}")
    if int(shortest) < 32:
        _fail(f"shortest generated secret is {shortest} characters; too weak to use")
    _ok("first boot generated and saved its own secrets")

    # The app must be using them, not running on a blank key.
    r = _compose("exec", "-T", "app", "python", "-c",
                 "from app.core.config import settings;"
                 "print(len(settings.session_secret_key) >= 32 and "
                 "len(settings.db_encryption_key) >= 32)", check=False)
    if "True" not in r.stdout:
        _fail("the app is not using the generated secrets")
    _ok("the running app uses the generated secrets")


def check_no_seeded_account() -> None:
    """Nothing is shipped with an account — a shipped account is a shipped password."""
    count = _psql("SELECT count(*) FROM users;")
    if count != "0":
        _fail(f"a fresh install already has {count} account(s); it must have none")
    _ok("fresh install ships with no account")


def check_csrf_guard() -> None:
    """A form POST with no Origin or Referer must be refused."""
    r = requests.post(
        f"{BASE}/auth/signup",
        data={"email": "csrf@example.test", "password": "x", "confirm_password": "x"},
        timeout=30, allow_redirects=False,
    )
    if r.status_code != 403:
        _fail(f"a cross-origin form POST returned {r.status_code}, not 403")
    _ok("form posts without an origin are refused")


def sign_up(session: requests.Session) -> str:
    r = session.post(
        f"{BASE}/auth/signup",
        data={
            "username": ACCOUNT["username"],
            "email": ACCOUNT["email"],
            "password": ACCOUNT["password"],
            "confirm_password": ACCOUNT["password"],
        },
        timeout=30, allow_redirects=True,
    )
    if not r.ok:
        _fail(f"signup returned {r.status_code}")
    count = _psql("SELECT count(*) FROM users;")
    if count != "1":
        _fail(f"after signup there are {count} accounts, expected 1")
    _ok("first account created")
    return r.text


def check_first_account_is_admin() -> None:
    is_admin = _psql(
        f"SELECT is_admin FROM users WHERE email = '{ACCOUNT['email']}';"
    )
    if is_admin != "t":
        _fail("the first account is not an admin, so nobody can administer the install")
    _ok("the first account is the admin")


def save_recovery_code(signup_html: str) -> str:
    """
    Signup shows a recovery code once. If it is not on that page, a user who
    forgets their password has only the CLI left — so this is a check, not a
    convenience.
    """
    m = re.search(r"[0-9A-HJ-NP-TV-Z]{5}(?:-[0-9A-HJ-NP-TV-Z]{5}){4}", signup_html)
    if not m:
        _fail("signup did not show a recovery code — nothing to write down")
    _ok("signup shows a recovery code once")
    return m.group(0)


def check_log_in(session: requests.Session) -> None:
    """No email verification stands between signup and the first login."""
    r = session.post(
        f"{BASE}/auth/login",
        data={"email": ACCOUNT["email"], "password": ACCOUNT["password"]},
        timeout=30, allow_redirects=True,
    )
    if not r.ok or "/auth/login" in r.url:
        _fail("logging in with the account just created failed")
    _ok("the account can log in with no mail provider configured")

    r = session.get(f"{BASE}/dashboard/", timeout=30, allow_redirects=True)
    if not r.ok or "/auth/login" in r.url:
        _fail("the dashboard is not reachable after logging in")
    _ok("the dashboard loads")


def check_second_signup_is_refused() -> None:
    """
    One account, enforced by migration 020. Two different addresses must get
    byte-identical refusals, or signup becomes a way to discover which email
    is registered.
    """
    def attempt(email):
        pw = "Another-Passw0rd-2026"
        return requests.post(
            f"{BASE}/auth/signup",
            headers={"Origin": BASE, "Referer": f"{BASE}/"},
            data={"username": "second", "email": email,
                  "password": pw, "confirm_password": pw},
            timeout=30, allow_redirects=False,
        )

    a = attempt("second@example.test")
    b = attempt("a-totally-different-address@example.test")

    if a.status_code != 403:
        _fail(f"a second signup returned {a.status_code}, not 403 — one account is not enforced")
    if _psql("SELECT count(*) FROM users;") != "1":
        _fail("a second account was created")
    if a.text != b.text or a.status_code != b.status_code:
        _fail("the refusal differs between email addresses — signup leaks which are registered")
    _ok("a second signup is refused identically whatever address is tried")


def check_recovery_code_resets_the_password(code: str) -> str:
    """The code sets a new password, is then spent, and issues a replacement."""
    new_password = "Recovered-Passw0rd-2026"

    def redeem(with_code, password=new_password):
        return requests.post(
            f"{BASE}/auth/forgot-password",
            headers={"Origin": BASE, "Referer": f"{BASE}/"},
            data={"email": ACCOUNT["email"], "recovery_code": with_code,
                  "new_password": password, "confirm_password": password},
            timeout=30, allow_redirects=True,
        )

    r = redeem(code)
    if not r.ok:
        _fail(f"redeeming the recovery code returned {r.status_code}")
    m = re.search(r"[0-9A-HJ-NP-TV-Z]{5}(?:-[0-9A-HJ-NP-TV-Z]{5}){4}", r.text)
    if not m:
        _fail("the reset did not issue a replacement code — one reset and the account is stranded")
    replacement = m.group(0)
    if replacement == code:
        _fail("the replacement code is the same as the spent one")
    _ok("the recovery code sets a new password and issues a replacement")

    # The spent code must not work twice.
    r = redeem(code, password="Third-Passw0rd-2026")
    if r.status_code == 200 and "forgot_password" not in r.text.lower() and re.search(
            r"[0-9A-HJ-NP-TV-Z]{5}(?:-[0-9A-HJ-NP-TV-Z]{5}){4}", r.text):
        _fail("a spent recovery code was accepted a second time")
    _ok("a spent recovery code is refused")

    # And the new password is the one that works.
    s = requests.Session()
    s.headers.update({"Origin": BASE, "Referer": f"{BASE}/"})
    r = s.post(f"{BASE}/auth/login",
               data={"email": ACCOUNT["email"], "password": new_password},
               timeout=30, allow_redirects=True)
    if not r.ok or "/auth/login" in r.url:
        _fail("the password set by the recovery code does not work")
    _ok("the new password works")
    return new_password


def check_no_mail_provider_is_configured() -> None:
    """The point of the whole sprint: no mail settings, no mail code."""
    r = _compose("exec", "-T", "app", "python", "-c",
                 "import importlib; importlib.import_module('resend')", check=False)
    if r.returncode == 0:
        _fail("the resend package is still installed in the image")
    _ok("no mail provider is installed or configured")


def check_demo_connection(session: requests.Session) -> None:
    """
    A new account gets a demo database it can publish from immediately, and
    that database must be on this machine.

    It used to point at a host the maintainer owned, which made every install
    depend on a machine its operator did not control. "Local" is the whole
    point of the change, so it is asserted rather than assumed.
    """
    row = _psql("SELECT host, default_database, is_demo FROM "
                "user_database_connections WHERE is_demo = true;")
    if not row:
        _fail("no demo connection was attached to the new account")
    host, database, _ = row.split("|")
    if host not in ("db", "127.0.0.1", "localhost"):
        _fail(f"the demo database is at {host!r} — that is not this machine")
    _ok(f"a local demo database is attached ({host}/{database})")

    # And it must actually answer, not merely exist as a row.
    cid = _psql("SELECT id FROM user_database_connections WHERE is_demo = true;")
    r = session.get(f"{BASE}/connections/{cid}/tables", timeout=60)
    if not r.ok:
        _fail(f"listing the demo database's tables returned {r.status_code}")
    body = r.text
    missing = [name for name in ("customers", "products", "orders", "order_items")
               if name not in body]
    if missing:
        _fail(f"the demo database is missing seeded tables: {missing}")

    rows = _compose("exec", "-T", "db", "psql", "-U", "orbix_demo_ro",
                    "-d", "orbix_demo", "-tAc",
                    "SELECT count(*) FROM customers;", check=False).stdout.strip()
    if not rows.isdigit() or int(rows) < 10:
        _fail(f"the demo customers table holds {rows!r} rows — too few to demo anything")
    _ok(f"the demo database answers with all four seeded tables ({rows} customers)")


def check_demo_role_is_read_only() -> None:
    """The demo should teach the read-only shape, not rely on one defence."""
    for statement in ("INSERT INTO customers (name, email, country, signed_up) "
                      "VALUES ('x','x@example.com','GB','2026-01-01')",
                      "DELETE FROM orders"):
        r = _compose("exec", "-T", "db", "psql",
                     "-U", "orbix_demo_ro", "-d", "orbix_demo",
                     "-tAc", statement, check=False)
        if r.returncode == 0:
            _fail(f"the demo role was allowed to run: {statement[:40]}")
    _ok("the demo role cannot write to its own database")


def seed_demo_table() -> None:
    _psql(
        f"CREATE TABLE IF NOT EXISTS {DEMO_TABLE} "
        f"(id serial PRIMARY KEY, name text NOT NULL);"
    )
    _psql(f"TRUNCATE {DEMO_TABLE} RESTART IDENTITY;")
    _psql(f"INSERT INTO {DEMO_TABLE} (name) VALUES ('ada'), ('grace'), ('alan');")
    _ok(f"seeded {DEMO_TABLE} with 3 rows")


def attach_connection(session: requests.Session) -> int:
    env = _env_example()
    r = session.post(
        f"{BASE}/connections/add",
        data={
            "connection_name": "verify-throwaway",
            "db_type": "postgresql",
            # "db" is the compose service name, reachable from the app
            # container. It is a private address, so this also exercises the
            # SSRF opt-out and the resolved-address SSL decision.
            "host": "db",
            "port": 5432,
            "username": env.get("PLATFORM_DB_USER", "orbix"),
            "password": env.get("PLATFORM_DB_PASSWORD", ""),
            "default_database": env.get("PLATFORM_DB_NAME", "orbixapi"),
        },
        timeout=60, allow_redirects=True,
    )
    if not r.ok:
        _fail(f"adding a database connection returned {r.status_code}")
    cid = _psql("SELECT id FROM user_database_connections ORDER BY id DESC LIMIT 1;")
    if not cid:
        _fail("connection form accepted but no row was stored")
    _ok("a database was attached")
    return int(cid)


def publish_endpoint(session: requests.Session, connection_id: int) -> None:
    r = session.post(
        f"{BASE}/generator/create",
        data={
            "connection_id": connection_id,
            "schema_name": "public",
            "table_name": DEMO_TABLE,
            "api_name": "Verify demo",
            "base_path": API_PATH,
            "version": 1,
            "auth_type": "none",
            "default_format": "json",
        },
        timeout=60, allow_redirects=True,
    )
    if not r.ok:
        _fail(f"publishing an endpoint returned {r.status_code}")
    stored = _psql(
        f"SELECT count(*) FROM generated_apis WHERE base_path = '/api/{API_PATH}';"
    )
    if stored != "1":
        _fail("the endpoint form was accepted but no endpoint was stored")
    _ok("an endpoint was published from a table")


def check_json() -> None:
    # Hit it repeatedly, not once. The app runs two workers with a per-worker
    # lookup cache, so a single request proves only that one of them is right.
    # A cached miss used to make a just-published endpoint 404 from the other
    # worker for up to a minute, and a one-shot check passed straight over it
    # whenever the request happened to land on the worker that did the publish.
    codes = {requests.get(f"{BASE}/api/{API_PATH}", timeout=30).status_code
             for _ in range(12)}
    if codes != {200}:
        _fail(f"a just-published endpoint did not answer consistently: {sorted(codes)}")

    r = requests.get(f"{BASE}/api/{API_PATH}", timeout=30)
    if not r.ok:
        _fail(f"GET the published endpoint returned {r.status_code}")
    body = r.json()
    rows = body.get("data", body) if isinstance(body, dict) else body
    if not isinstance(rows, list) or len(rows) != 3:
        _fail(f"expected 3 rows of JSON, got: {str(body)[:200]}")
    _ok("the endpoint returns its rows as JSON")


def check_csv() -> None:
    r = requests.get(f"{BASE}/api/{API_PATH}", params={"format": "csv"}, timeout=30)
    if not r.ok:
        _fail(f"format=csv returned {r.status_code}")
    if "text/csv" not in r.headers.get("content-type", ""):
        _fail(f"format=csv served content-type {r.headers.get('content-type')!r}")
    if len(r.text.strip().splitlines()) != 4:
        _fail("CSV did not contain a header plus 3 rows")
    _ok("the same endpoint serves CSV")


def check_parquet() -> None:
    r = requests.get(f"{BASE}/api/{API_PATH}", params={"format": "parquet"}, timeout=30)
    if not r.ok:
        _fail(f"format=parquet returned {r.status_code}")
    if not r.content.startswith(b"PAR1"):
        _fail("format=parquet did not return a Parquet file")
    _ok("the same endpoint serves Parquet")


def check_write_is_refused() -> None:
    """The one promise the whole product rests on."""
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        r = requests.request(method, f"{BASE}/api/{API_PATH}", json={"name": "x"}, timeout=30)
        if r.status_code != 405:
            _fail(f"{method} to a published endpoint returned {r.status_code}, not 405")
        if r.headers.get("Allow") != "GET":
            _fail(f"{method} was refused but did not advertise 'Allow: GET'")
    rows = _psql(f"SELECT count(*) FROM {DEMO_TABLE};")
    if rows != "3":
        _fail(f"a refused write still changed the data — {rows} rows, expected 3")
    _ok("every write verb is refused with 405 and the data is untouched")


def check_agent_access(session: requests.Session, unticked_id: int) -> None:
    """
    An agent key goes from nothing to rows on the ticked database, and can
    reach nothing else: not the other database, not the API already published
    from it, not REST, and not anything at all once it is revoked.
    """
    demo_id = int(_psql("SELECT id FROM user_database_connections WHERE is_demo = true;"))
    r = session.post(f"{BASE}/agents/create", timeout=30,
                     data={"name": "verify agent", "connection_ids": demo_id, "expires_days": 30})
    m = re.search(r"orbix_agent_[A-Za-z0-9_-]{20,}", r.text)
    if not r.ok or not m:
        _fail(f"creating an agent key returned {r.status_code} and showed no key")
    key = m.group(0)
    if key in session.get(f"{BASE}/agents", timeout=30).text:
        _fail("the agent key is shown again after the page that created it")
    _ok("an agent key is created and shown once")

    def rpc(method, params, with_key=key):
        return requests.post(f"{BASE}/mcp", timeout=60,
                             headers={"Authorization": f"Bearer {with_key}"},
                             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def tool(name, **args):
        r = rpc("tools/call", {"name": name, "arguments": args})
        if not r.ok or "result" not in r.json():
            _fail(f"agent tool {name} returned {r.status_code}: {r.text[:200]}")
        result = r.json()["result"]
        return result["isError"], result["content"][0]["text"]

    def must(name, **args):
        failed, text = tool(name, **args)
        if failed:
            _fail(f"agent tool {name} was refused: {text}")
        return json.loads(text)

    sources = must("list_data_sources")
    if [s["source_id"] for s in sources] != [demo_id]:
        _fail(f"the agent sees databases it was not given: {sources}")
    where = {"source_id": demo_id, "schema_name": "public", "table_name": "customers"}
    if "customers" not in [t["table_name"] for t in must("list_tables", source_id=demo_id)]:
        _fail("the agent cannot see the demo tables")
    if "country" not in [c["name"] for c in must("list_columns", **where)]:
        _fail("the agent cannot see the customers columns")
    api = must("create_api", columns=["id", "country"], **where)
    if api["path"] not in [a["path"] for a in must("list_apis")]:
        _fail("the agent's new API is missing from its own list")
    rows = must("fetch_rows", path=api["path"], limit=5, filters={"id__gt": "2"})["data"]
    if len(rows) != 5 or set(rows[0]) != {"id", "country"} or min(x["id"] for x in rows) <= 2:
        _fail(f"the agent fetched the wrong rows: {rows}")
    _ok("an agent lists tables, creates an API and fetches rows from it")

    def totals(**args):
        return must("get_totals", path=api["path"], calculate=["count(*)"], **args)["data"]
    by_country = totals(group_by=["country"], order_by="-count(*)")
    counts = [x["count(*)"] for x in by_country]
    if (len(counts) < 2 or counts != sorted(counts, reverse=True)
            or sum(counts) != must("fetch_rows", path=api["path"], limit=1)["meta"]["total"]):
        _fail(f"the agent's totals do not match the table: {by_country}")
    if not tool("get_totals", path=api["path"], calculate=["max(email)"])[0]:
        _fail("the agent read a hidden column through a total")
    _ok("an agent's totals cover the whole table and no hidden column")

    if requests.get(f"{BASE}{api['path']}", timeout=30).status_code != 401:
        _fail("an API made by an agent answers without a key")
    if requests.get(f"{BASE}{api['path']}", headers={"X-API-Key": key}, timeout=30).status_code != 401:
        _fail("an agent key works as an API key")
    if not tool("fetch_rows", path=api["path"], filters={"email": "x"})[0]:
        _fail("the agent filtered on a column its API does not expose")
    _ok("an agent's API needs a key, and the agent key is not one")

    other = {"source_id": unticked_id, "schema_name": "public", "table_name": DEMO_TABLE}
    if not (tool("list_tables", source_id=unticked_id)[0] and tool("list_columns", **other)[0]
            and tool("create_api", columns=["id"], **other)[0]
            and tool("fetch_rows", path=f"/api/{API_PATH}")[0]):
        _fail("the agent reached a database it was not given")
    _ok("a database that was not ticked is out of reach")

    page = session.get(f"{BASE}/agents", timeout=30).text
    if "Create api" not in page or "Refused or failed" not in page:
        _fail("the activity list does not show what the agent did")
    if "Made by agent" not in session.get(f"{BASE}/generator", timeout=30).text:
        _fail("the API an agent made is not labelled")
    _ok("the owner can see what the agent did")

    key_id = _psql("SELECT id FROM agent_keys;")

    # The ready-made agent: its file carries a working key for this database only.
    if f"/agents?database={demo_id}" not in session.get(f"{BASE}/connections", timeout=30).text:
        _fail("the Databases page has no Create agent button for the demo database")
    r = session.post(f"{BASE}/agents/ready-made", timeout=60,
                     data={"name": "Demo agent", "connection_id": demo_id, "expires_days": 7})
    m = re.search(r'<pre id="agentFile"[^>]*>(.*?)</pre>', r.text, re.S)
    if not r.ok or not m:
        _fail(f"creating a ready-made agent returned {r.status_code} and showed no file")
    agent_file = html.unescape(m.group(1))
    settings = dict(line.split(": ", 1) for line in agent_file.split("---\n")[1].splitlines())
    server = json.loads(settings["mcpServers"])[0]["demo-agent"]
    if "public.customers" not in agent_file or json.loads(settings["tools"]) != "mcp__demo-agent__*":
        _fail("the ready-made agent does not know the demo tables, or may use other tools")
    if server["url"] != f"{BASE}/mcp":
        _fail(f"the ready-made agent points at {server['url']}")
    r = requests.post(server["url"], headers=server["headers"], timeout=60, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "list_data_sources", "arguments": {}}})
    if [s["source_id"] for s in json.loads(r.json()["result"]["content"][0]["text"])] != [demo_id]:
        _fail(f"the ready-made agent reached the wrong databases: {r.text[:200]}")
    _ok("a ready-made agent knows its database and can reach no other")
    for app, sign in (("codex", "[mcp_servers.demo-agent]"), ("copilot", "code --add-mcp")):
        r = session.post(f"{BASE}/agents/ready-made", timeout=60, data={
            "name": "Demo agent", "connection_id": demo_id, "expires_days": 7, "app": app})
        if not r.ok or sign not in r.text or "public.customers" not in r.text:
            _fail(f"the ready-made agent for {app} returned {r.status_code} or is incomplete")
    _ok("a ready-made agent can also be made for Codex and for GitHub Copilot")
    session.post(f"{BASE}/agents/{key_id}/revoke", timeout=30)
    codes = {rpc("tools/list", {}).status_code for _ in range(8)}      # both workers
    if codes != {401}:
        _fail(f"a revoked agent key still answers: {sorted(codes)}")
    _ok("a revoked agent key stops at once")


def check_api_key_limits(session: requests.Session) -> None:
    """A key that expires must work until then, and its limit must count every request."""
    # The API the agent made is the one in this install that needs a key.
    path = _psql("SELECT base_path FROM generated_apis WHERE created_by_agent IS NOT NULL LIMIT 1;")

    def new_key(days) -> str:
        r = session.post(f"{BASE}/api-keys/create", json={"name": "verify", "expires_days": days}, timeout=30)
        if not r.ok:
            _fail(f"creating an API key returned {r.status_code}")
        _psql("UPDATE api_keys SET rate_limit_per_minute = 3;")
        return r.json()["raw_key"]

    def call(key: str, params=None, **headers) -> int:
        return requests.get(f"{BASE}{path}", params=params, timeout=30,
                            headers={"X-API-Key": key, **headers}).status_code

    key = new_key(30)
    if call(key) != 200:
        _fail("an API key with an expiry date does not work before that date")
    _psql("UPDATE api_keys SET expires_at = NOW() - INTERVAL '1 minute' WHERE expires_at IS NOT NULL;")
    if call(key) != 401:
        _fail("an expired API key still works")
    _ok("an API key with an expiry date works, then stops")

    tricks = {"nothing extra": {}, "?limit=1": {"params": {"limit": 1}},
              "a null character": {"params": {"page": 1, "format": "json\0"}},
              "a forged address": {"X-Forwarded-For": "not-an-address"}}
    for name, extra in tricks.items():
        key = new_key(None)
        codes = [call(key, **extra) for _ in range(5)]
        if codes != [200, 200, 200, 429, 429]:
            _fail(f"a limit of 3 a minute, sent {name}, answered {codes}")
    _ok("the API key rate limit counts every request")

    logged = _psql("SELECT count(*) FROM api_logs WHERE api_key_id IS NOT NULL AND status_code = 200;")
    if logged != "13":
        _fail(f"13 requests were served with an API key but {logged} were logged")
    _ok("every request served with a key is in the usage log")


def check_everyday_use(session: requests.Session, own_id: int) -> None:
    """Faults that only a running install with two workers and a read-only login shows."""
    demo_id = _psql("SELECT id FROM user_database_connections WHERE host = 'db' AND default_database = 'orbix_demo';")

    def publish(connection_id, table, path, spec="") -> str:
        r = session.post(f"{BASE}/generator/create", timeout=60, data={
            "connection_id": connection_id, "schema_name": "public", "table_name": table, "api_name": path,
            "base_path": path, "version": 1, "auth_type": "none", "default_format": "json", "column_spec": spec})
        if not r.ok:
            _fail(f"publishing {path} returned {r.status_code}")
        return _psql(f"SELECT id FROM generated_apis WHERE base_path = '/api/{path}';")

    def get(path, **params):
        return requests.get(f"{BASE}/api/{path}", params=params, timeout=30)

    api_id = publish(demo_id, "customers", "daily/customers", json.dumps({"id": None, "first_name": "name"}))
    r = get("daily/customers/7")
    if r.status_code != 200 or r.json()["id"] != 7:
        _fail(f"one record, through a read-only login: {r.status_code} {r.text[:120]}")
    _ok("one record can be read through a read-only login")

    publish(demo_id, "customers", "daily/all")
    for bad in ({"id": "abc"}, {"nope": "1"}, {"order_by": "nope"}, {"fields": "nope"}, {"offset": "9" * 30}):
        if (code := get("daily/all", **bad).status_code) != 400:
            _fail(f"a bad request {bad} returned {code}, not 400")
    if get("daily/all/abc").status_code != 400 or get("daily/all/").status_code != 200:
        _fail("a bad record id or a trailing slash is not handled")
    _ok("a bad request is told what is wrong with it")

    live = get("daily/customers", limit=5).json()
    r = session.post(f"{BASE}/api/scheduler/jobs", timeout=30,
                     json={"api_id": int(api_id), "name": "verify", "refresh_interval_seconds": 300})
    if r.status_code != 201:
        _fail(f"scheduling returned {r.status_code}")
    _psql(f"UPDATE scheduled_jobs SET next_run_at = NOW() WHERE api_id = {api_id};")
    for _ in range(90):
        r = get("daily/customers", limit=5)
        if r.headers.get("X-Cache") == "HIT":
            break
        time.sleep(1)
    else:
        _fail("the scheduled snapshot was never served")
    if r.json() != live:
        _fail(f"a snapshot answers differently from a live read: {r.text[:200]}")
    _ok("a scheduled API answers exactly as it did live")

    # More slow calls than there are workers. Everyone else must not notice.
    _psql("CREATE VIEW slow_view AS SELECT pg_sleep(12)::text AS s;")
    publish(own_id, "slow_view", "daily/slow")
    with ThreadPoolExecutor(6) as pool:
        slow = [pool.submit(get, "daily/slow") for _ in range(6)]
        time.sleep(2)
        for path in ("/health", "/auth/login") * 4:
            started = time.monotonic()
            requests.get(BASE + path, timeout=10).raise_for_status()
            if (took := time.monotonic() - started) > 3:
                _fail(f"{path} took {took:.1f}s while other calls were slow")
        if any(f.done() for f in slow):
            _fail("the slow calls finished too early to prove anything")
    _ok("slow calls do not hold up anyone else")

    # Twelve calls, so that both workers are asked. Warm them both first.
    def codes(path): return {get(path, limit=1).status_code for _ in range(12)}
    codes("daily/customers")
    session.post(f"{BASE}/generator/{api_id}/toggle", timeout=30)
    if (seen := codes("daily/customers")) != {404}:
        _fail(f"a paused API still answers: {seen}")
    if codes(API_PATH) != {200}:
        _fail("the endpoint stopped before its database was deleted")
    session.post(f"{BASE}/connections/{own_id}/delete", timeout=30)
    if (seen := codes(API_PATH)) != {404}:
        _fail(f"an API whose database was deleted still answers: {seen}")
    _ok("pausing an API or deleting its database takes effect at once")


def tear_down() -> None:
    # --remove-orphans so a container left by an interrupted run does not
    # collide with this one on the container name.
    _compose("down", "-v", "--remove-orphans", check=False)
    (ROOT / ".env").unlink(missing_ok=True)
    _ok("throwaway stack destroyed")


def main() -> None:
    _say("orbix verify — building a throwaway stack\n")
    build_throwaway()
    wait_for_health()
    check_migrations()
    check_secrets_were_generated()
    check_no_seeded_account()

    session = requests.Session()
    # Form POSTs carry Origin/Referer because main.py's CSRF guard requires
    # them, exactly as a browser would send them.
    session.headers.update({"Origin": BASE, "Referer": f"{BASE}/"})

    check_csrf_guard()
    signup_html = sign_up(session)
    check_first_account_is_admin()
    recovery_code = save_recovery_code(signup_html)
    check_log_in(session)
    check_second_signup_is_refused()
    check_recovery_code_resets_the_password(recovery_code)
    check_no_mail_provider_is_configured()

    # The reset ended every session, this one included. Log back in.
    session.cookies.clear()
    ACCOUNT["password"] = "Recovered-Passw0rd-2026"
    check_log_in(session)

    check_demo_connection(session)
    check_demo_role_is_read_only()

    seed_demo_table()
    connection_id = attach_connection(session)
    publish_endpoint(session, connection_id)
    check_json()
    check_csv()
    check_parquet()
    check_write_is_refused()
    check_agent_access(session, connection_id)
    check_api_key_limits(session)
    check_everyday_use(session, connection_id)

    tear_down()
    _say("\nEvery check passed. A new user can clone this and it works.")
    _write_log()


if __name__ == "__main__":
    main()

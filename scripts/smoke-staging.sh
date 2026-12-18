#!/usr/bin/env bash
# scripts/smoke-staging.sh — post-deploy smoke checks against a running app.
#
# Run this against staging after each deploy. If any check fails, DO NOT
# promote to production — debug and re-deploy first.
#
# Usage:
#   ./scripts/smoke-staging.sh https://staging.orbixapi.com
#   ./scripts/smoke-staging.sh https://orbix-staging.up.railway.app
#
# Exit code 0 = all green. Non-zero = at least one check failed; the failing
# check is logged with its expected vs actual response.
set -uo pipefail   # intentionally NOT -e — we want every check to run

BASE_URL="${1:-}"
if [[ -z "$BASE_URL" ]]; then
  echo "usage: $0 <base-url>   e.g. https://staging.orbixapi.com" >&2
  exit 2
fi
BASE_URL="${BASE_URL%/}"   # strip trailing slash

# ── small helpers ──────────────────────────────────────────────────────────
FAIL_COUNT=0
PASS_COUNT=0

_pass() { echo "  ✓ $1"; PASS_COUNT=$((PASS_COUNT + 1)); }
_fail() { echo "  ✗ $1"; echo "      $2"; FAIL_COUNT=$((FAIL_COUNT + 1)); }

_status() {
  # _status URL → echoes HTTP status code (or 000 on connection failure)
  curl -sS -o /dev/null -w "%{http_code}" --max-time 10 "$1"
}

_body_contains() {
  # _body_contains URL "needle" → 0 if found, 1 if not
  #
  # Buffer the body to a variable before grepping. The naive
  #   curl ... | grep -qF "$2"
  # form deadlocks against pipefail: grep -q exits on first match,
  # curl then gets SIGPIPE and exits 23, pipefail propagates 23 as
  # the pipeline's exit code → false negative "not found" even when
  # the needle WAS in the body.
  local body
  body=$(curl -sS --max-time 10 "$1") || return 1
  grep -qF "$2" <<< "$body"
}

# ── checks ─────────────────────────────────────────────────────────────────
echo "→ Smoke-testing $BASE_URL"
echo ""

# 1. /health — Railway/Docker liveness probe. Always 200.
status=$(_status "$BASE_URL/health")
if [[ "$status" == "200" ]]; then
  _pass "GET /health → 200"
else
  _fail "GET /health" "expected 200, got $status"
fi

# 2. Landing page renders. Catches template-compile regressions.
status=$(_status "$BASE_URL/")
if [[ "$status" == "200" ]]; then
  _pass "GET / → 200"
else
  _fail "GET /" "expected 200, got $status"
fi

# 3. Login page renders. Catches auth template regressions.
status=$(_status "$BASE_URL/auth/login")
if [[ "$status" == "200" ]]; then
  _pass "GET /auth/login → 200"
else
  _fail "GET /auth/login" "expected 200, got $status"
fi

# 4. Signup page renders + contains the form field we POST against in #5.
if _body_contains "$BASE_URL/auth/signup" 'name="email"'; then
  _pass "GET /auth/signup → form rendered"
else
  _fail "GET /auth/signup" "page did not contain name=\"email\" input"
fi

# 5. POST /auth/signup with an obviously-throwaway email.
#    Whether the email already exists or not, post-enumeration-fix the
#    response should be 200 + the verify-email-sent template. We accept
#    either signal: status 200, OR text "Verify your email" / "verification link"
#    in the body.
TS=$(date +%s)
THROWAWAY="smoke_${TS}@orbix.staging"
# CSRF middleware (app/main.py:CsrfMiddleware) blocks POSTs missing same-host
# Origin/Referer. We send a matching Referer so the request looks like a real
# form submission. X-Requested-With would also work; Referer is the most
# realistic shape and exercises the production code path.
signup_response=$(
  curl -sS -o /tmp/smoke_signup.html -w "%{http_code}" --max-time 15 \
    -X POST "$BASE_URL/auth/signup" \
    -H "Referer: $BASE_URL/auth/signup" \
    -d "email=${THROWAWAY}" \
    -d "password=StagingTest1!" \
    -d "confirm_password=StagingTest1!"
)
if [[ "$signup_response" == "200" ]] && grep -qi "verif" /tmp/smoke_signup.html; then
  _pass "POST /auth/signup (throwaway email) → 200 + verify-email page"
else
  _fail "POST /auth/signup" "expected 200 + verify-email page, got status $signup_response"
fi
rm -f /tmp/smoke_signup.html

# 6. /auth/forgot-password — the other enumeration-safe flow. Must accept
#    any email and respond 200.
fp_response=$(
  curl -sS -o /dev/null -w "%{http_code}" --max-time 15 \
    -X POST "$BASE_URL/auth/forgot-password" \
    -H "Referer: $BASE_URL/auth/forgot-password" \
    -d "email=ghost-${TS}@orbix.staging"
)
if [[ "$fp_response" == "200" ]]; then
  _pass "POST /auth/forgot-password (unknown email) → 200"
else
  _fail "POST /auth/forgot-password" "expected 200, got $fp_response"
fi

# 7. /auth/forgot-password GET — page renders. Catches template-compile
#    regressions on the reset-link entry form.
status=$(_status "$BASE_URL/auth/forgot-password")
if [[ "$status" == "200" ]]; then
  _pass "GET /auth/forgot-password → 200"
else
  _fail "GET /auth/forgot-password" "expected 200, got $status"
fi

# 8. Auth guards on protected routes — unauthenticated GET must redirect
#    to /auth/login (or return a 200 that's actually the login page). This
#    catches the "we accidentally made a private route public" regression
#    that no other check covers.
for protected in /dashboard/ /connections/ /generator/ /api-keys/; do
  # -o /dev/null discards body, -w prints headers we care about
  result=$(curl -sS -o /tmp/smoke_auth_body --max-time 10 \
    -w "%{http_code} %{redirect_url}" "$BASE_URL$protected" 2>/dev/null || echo "000 ")
  status="${result%% *}"
  location="${result#* }"

  if [[ "$status" =~ ^30[1-8]$ ]] && [[ "$location" == *login* ]]; then
    _pass "GET $protected → ${status} redirect to login"
  elif [[ "$status" == "200" ]] && grep -qi "login\|sign in" /tmp/smoke_auth_body; then
    _pass "GET $protected → 200 (login page rendered inline)"
  else
    _fail "GET $protected" "unauthed access returned $status (location='$location') — route not guarded!"
  fi
done
rm -f /tmp/smoke_auth_body

# 9. CSRF guard — a plain POST with no Origin / Referer / X-Requested-With
#    must be rejected. If this check passes silently (200), the CSRF
#    middleware has been removed or disabled.
csrf_status=$(
  curl -sS -o /dev/null -w "%{http_code}" --max-time 10 \
    -X POST "$BASE_URL/connections/add" \
    -d "test=1" 2>/dev/null || echo "000"
)
# 403 = CSRF blocked outright (ideal). 401/302 = auth/login redirect kicked in
# first — also fine; the POST never reached a handler.
if [[ "$csrf_status" == "403" ]]; then
  _pass "POST /connections/add (no CSRF headers) → 403"
elif [[ "$csrf_status" == "401" || "$csrf_status" == "302" || "$csrf_status" == "303" ]]; then
  _pass "POST /connections/add (no CSRF headers) → $csrf_status (auth gate intercepted first — also safe)"
else
  _fail "POST /connections/add" "expected 403/401/302, got $csrf_status — CSRF middleware may be disabled!"
fi

# ── summary ────────────────────────────────────────────────────────────────
echo ""
echo "→ ${PASS_COUNT} passed, ${FAIL_COUNT} failed"
if [[ $FAIL_COUNT -gt 0 ]]; then
  echo ""
  echo "DO NOT PROMOTE TO PRODUCTION."
  exit 1
fi
echo "OK — safe to promote."

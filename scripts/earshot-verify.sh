#!/usr/bin/env bash
# Read-only deployment checks. Never prints raw logs, credentials or tokens.
set -uo pipefail
umask 077
if (( $# != 4 )); then
  echo "Usage: $0 CONTAINER LOCAL_URL PUBLIC_URL_OR_DASH EXPECTED_IMAGE_ID" >&2
  exit 2
fi
container=$1 local_url=${2%/} public_url=${3%/} expected=$4
case "$local_url" in http://127.0.0.1:*|http://localhost:*) ;; *) echo "Local URL must be loopback HTTP"; exit 2;; esac
if [[ "$public_url" != "-" && "$public_url" != https://* ]]; then echo "Public URL must be HTTPS or -"; exit 2; fi
for cmd in docker curl python3; do command -v "$cmd" >/dev/null || exit 2; done
pass=0 fail=0 warn=0
check() { if [[ "$2" == "$3" ]]; then echo "[PASS] $1: $2"; ((pass+=1)); else echo "[FAIL] $1: expected $3, got $2"; ((fail+=1)); fi; }
warning() { echo "[WARN] $*"; ((warn+=1)); }
inspect() { docker inspect --format "$1" "$container"; }
echo "Earshot verification $(date -Is): $container"
docker inspect "$container" >/dev/null 2>&1 || exit 2
check image "$(inspect '{{.Image}}')" "$expected"
check running "$(inspect '{{.State.Status}}')" running
check health "$(inspect '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}')" healthy
check user "$(inspect '{{.Config.User}}')" 10001:10001
check uid "$(docker exec "$container" id -u)" 10001
check gid "$(docker exec "$container" id -g)" 10001
check read_only "$(inspect '{{.HostConfig.ReadonlyRootfs}}')" true
check capabilities "$(inspect '{{json .HostConfig.CapDrop}}')" '["ALL"]'
check privileged "$(inspect '{{.HostConfig.Privileged}}')" false
check process_limit "$(inspect '{{.HostConfig.PidsLimit}}')" 256
security=$(inspect '{{json .HostConfig.SecurityOpt}}')
if [[ "$security" == *no-new-privileges* ]]; then check no_new_privileges true true; else check no_new_privileges false true; fi
inspect '{{range .Mounts}}{{println .Destination "writable=" .RW}}{{end}}'
check library_writable "$(inspect '{{range .Mounts}}{{if eq .Destination "/audiobooks"}}{{.RW}}{{end}}{{end}}')" false
check data_writable "$(inspect '{{range .Mounts}}{{if eq .Destination "/data"}}{{.RW}}{{end}}{{end}}')" true
inspect '{{range $n,$v := .NetworkSettings.Networks}}{{println $n $v.Aliases}}{{end}}'
docker port "$container"
tmp=$(mktemp -d) || exit 2
trap 'rm -rf "$tmp"' EXIT
for base in "$local_url" "$public_url"; do
  [[ "$base" == "-" ]] && continue
  for endpoint in health books me users; do
    want=401; [[ "$endpoint" == health ]] && want=200
    status=$(curl --silent --show-error --connect-timeout 5 --max-time 15 -D "$tmp/headers" -o "$tmp/body" -w '%{http_code}' "$base/api/$endpoint") || status=transport-error
    check "$base/$endpoint status" "$status" "$want"
    if [[ "$status" == 403 ]]; then grep -iE '^(cf-ray|cf-mitigated|server):' "$tmp/headers" || true; fi
    if [[ "$status" == "$want" ]]; then
      for header in 'cache-control:.*no-store' 'x-content-type-options:.*nosniff' 'referrer-policy:.*no-referrer'; do
        if grep -Eiq "^$header" "$tmp/headers"; then check "$endpoint $header" yes yes; else check "$endpoint $header" no yes; fi
      done
      if ! python3 - "$tmp/body" "$endpoint" <<'PY'
import json,sys
try:
    with open(sys.argv[1]) as f: data=json.load(f)
    assert isinstance(data,dict)
    assert data.get("ok") is True if sys.argv[2]=="health" else "error" in data
except Exception: sys.exit(1)
PY
      then check "$endpoint JSON contract" invalid valid; else check "$endpoint JSON contract" valid valid; fi
    fi
  done
done
if docker exec -i "$container" python - <<'PY'
import sqlite3,re,sys
from earshot import config
c=sqlite3.connect("file:/data/earshot.db?mode=ro",uri=True,timeout=15)
assert c.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
assert not config.ALLOW_QUERY_TOKEN
tokens=[r[0] for r in c.execute("SELECT token FROM tokens")]
assert all(re.fullmatch(r"sha256:[0-9a-f]{64}",t) for t in tokens)
print("Token format:", "verified" if tokens else "inconclusive (empty)")
for table in ("users","books","progress","bookmarks","listening_sessions","book_requests"):
    print(table,c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0])
c.close()
PY
then check database_and_config valid valid; else check database_and_config invalid valid; fi
# Count exception events, not individual traceback lines. No raw logs leave this check.
if docker logs --tail 500 "$container" >"$tmp/logs" 2>&1; then
  python3 "$(dirname "$0")/classify_logs.py" <"$tmp/logs" >"$tmp/log-summary"
  if [[ $? -eq 0 ]]; then
    cat "$tmp/log-summary"
    if grep -Fxq 'Unexpected indicators: 0' "$tmp/log-summary"; then
      check recent_log_indicators clear clear
    else
      warning "Unexpected application indicators; inspect protected logs manually"
    fi
  else
    warning "Log classification failed"
  fi
else
  warning "Container logs unavailable"
fi
if docker exec "$container" python -c 'import importlib.util; assert all(importlib.util.find_spec(m) is None for m in ("pip","ensurepip"))'; then
  check unused_installer absent absent
else
  check unused_installer present_or_unverified absent
fi
warning "Manual: authenticated routing, playback, recovery, exact-image vulnerability assessment and backup checks."
echo "Passed=$pass Failed=$fail Warnings=$warn"
((fail==0))

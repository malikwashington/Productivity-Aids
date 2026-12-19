# log_json.sh - one JSON line per event from POSIX sh, per ../SCHEMA.md. Source it; no jq needed.
#
# Answers "how does a deploy script or cron job log in the same schema as the services?".
#
#   . ./log_json.sh
#   LOG_SERVICE=deploy-job LOG_VERSION=1.0.0 LOG_ENV=prod
#   log_correlation "${INBOUND_CID:-}"            # accept an id or mint one; exports LOG_CORRELATION_ID
#   log_json info "deploy started" event=deploy.start target=web rows=12
#   log_json error "deploy failed" event=deploy.fail err.type=Timeout
#   curl -H "X-Correlation-ID: $LOG_CORRELATION_ID" -H "traceparent: $(log_traceparent)" ...
#
# Fields are key=value pairs. A value that is an integer, true, false or null is emitted bare;
# everything else is a JSON string. Keys on the deny list ($LOG_DENY_KEYS, space-separated) and
# common secret shapes in values (bearer tokens, key=value secrets, URL credentials, AKIA keys,
# JWTs) become [REDACTED]. LOG_LEVEL filters (debug|info|warn|error|fatal). Output: stdout, or
# appended to $LOG_FILE.
#
# One awk process per line (plus `date`), so it stays cheap where process start-up is slow.
# Needs an awk with interval expressions ({8,}): gawk, busybox awk, BSD awk, mawk >= 1.3.4.
# Limits: value redaction covers the common shapes listed above, a subset of the Python/Node
# pattern list; key deny-listing is identical.

: "${LOG_SERVICE:=unknown-service}" "${LOG_VERSION:=0.0.0}" "${LOG_ENV:=local}" "${LOG_LEVEL:=info}"
: "${LOG_DENY_KEYS:=password passwd pwd secret token authorization api_key apikey cookie set-cookie private_key client_secret credential session ssn x-api-key}"
: "${LOG_ALLOW_KEYS:=token_count tokens input_tokens output_tokens session_count}"

_log_level_num() {
  case "$1" in debug) echo 10 ;; info) echo 20 ;; warn) echo 30 ;; error) echo 40 ;; fatal) echo 50 ;; *) echo 0 ;; esac
}

log_correlation() {
  if printf '%s' "${1:-}" | grep -Eq '^[A-Za-z0-9._:-]{1,128}$'; then
    LOG_CORRELATION_ID=$1
  else
    LOG_CORRELATION_ID=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
  fi
  LOG_SPAN_ID=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
  export LOG_CORRELATION_ID LOG_SPAN_ID
  printf '%s\n' "$LOG_CORRELATION_ID"
}

log_traceparent() {
  _t=${LOG_CORRELATION_ID:-}
  if ! printf '%s' "$_t" | grep -Eq '^[0-9a-f]{32}$'; then
    _t=$(printf '%s' "$_t" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-32)
  fi
  printf '00-%s-%s-01\n' "$_t" "${LOG_SPAN_ID:-0000000000000001}"
}

_LOG_AWK='
function norm(k) { k = tolower(k); gsub(/[-_ ]/, "", k); return k }
function denied(k,   n, i, a, d) {
  n = norm(k)
  for (i = 1; i <= na; i++) if (n == norm(allow[i])) return 0
  for (i = 1; i <= nd; i++) { d = norm(deny[i]); if (d != "" && index(n, d)) return 1 }
  return 0
}
function redact(s,   i, guard, low) {
  for (i = 1; i <= np; i++) {
    guard = 0
    while (guard++ < 50 && match(tolower(s), pat[i]))
      s = substr(s, 1, RSTART - 1) "[REDACTED]" substr(s, RSTART + RLENGTH)
  }
  return s
}
function esc(s,   out, i, c) {
  gsub(/\\/, "\\\\", s); gsub(/"/, "\\\"", s); gsub(/\t/, "\\t", s); gsub(/\r/, "\\r", s); gsub(/\n/, "\\n", s)
  out = ""
  for (i = 1; i <= length(s); i++) { c = substr(s, i, 1); if (c >= " " || c == "\\") out = out c }
  return out
}
BEGIN {
  pat[1] = "bearer[[:space:]]+[a-z0-9._~+/=-]{8,}"
  pat[2] = "(password|passwd|pwd|secret|token|api[_-]?key)[[:space:]]*[=:][[:space:]]*[^[:space:],;&\"]+"
  pat[3] = "[a-z][a-z0-9+.-]*://[^/[:space:]:@]+:[^@[:space:]/]+@"
  pat[4] = "akia[0-9a-z]{16}"
  pat[5] = "eyj[a-z0-9_-]{5,}\\.[a-z0-9_-]{5,}\\.[a-z0-9_-]{5,}"
  pat[6] = "sk-[a-z0-9_-]{20,}"
  pat[7] = "gh[pousr]_[a-z0-9]{30,}"
  np = 7
  ts = ARGV[1]; lvl = ARGV[2]; msg = ARGV[3]
  nd = split(ARGV[4], deny, " "); na = split(ARGV[5], allow, " ")
  line = "{\"ts\":\"" ts "\",\"level\":\"" esc(lvl) "\",\"msg\":\"" esc(redact(msg)) "\",\"service\":\"" esc(ARGV[6]) \
         "\",\"version\":\"" esc(ARGV[7]) "\",\"env\":\"" esc(ARGV[8]) "\""
  if (ARGV[9] != "") line = line ",\"correlation_id\":\"" esc(ARGV[9]) "\",\"span_id\":\"" esc(ARGV[10]) "\""
  for (i = 11; i < ARGC; i++) {
    kv = ARGV[i]; eq = index(kv, "=")
    if (eq == 0) { k = kv; v = "" } else { k = substr(kv, 1, eq - 1); v = substr(kv, eq + 1) }
    if (k == "" || k ~ /^(ts|level|msg|service|version|env)$/) continue
    if (denied(k)) line = line ",\"" esc(k) "\":\"[REDACTED]\""
    else if (v ~ /^(-?(0|[1-9][0-9]*)(\.[0-9]+)?|true|false|null)$/ && length(v) <= 16) line = line ",\"" esc(k) "\":" v
    else line = line ",\"" esc(k) "\":\"" esc(redact(v)) "\""
  }
  print line "}"
  exit
}'

log_json() {
  _lvl=$1; _msg=$2; shift 2
  [ "$(_log_level_num "$_lvl")" -ge "$(_log_level_num "$LOG_LEVEL")" ] || return 0
  _ts=${LOG_TS:-$(date -u +%Y-%m-%dT%H:%M:%S.000Z)}
  if [ -n "${LOG_FILE:-}" ]; then
    awk "$_LOG_AWK" "$_ts" "$_lvl" "$_msg" "$LOG_DENY_KEYS" "$LOG_ALLOW_KEYS" "$LOG_SERVICE" "$LOG_VERSION" \
      "$LOG_ENV" "${LOG_CORRELATION_ID:-}" "${LOG_SPAN_ID:-}" "$@" >> "$LOG_FILE"
  else
    awk "$_LOG_AWK" "$_ts" "$_lvl" "$_msg" "$LOG_DENY_KEYS" "$LOG_ALLOW_KEYS" "$LOG_SERVICE" "$LOG_VERSION" \
      "$LOG_ENV" "${LOG_CORRELATION_ID:-}" "${LOG_SPAN_ID:-}" "$@"
  fi
}

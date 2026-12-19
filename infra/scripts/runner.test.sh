#!/usr/bin/env bash
# Offline test of runner.sh with a fake az: build only when the tag is missing, image by digest, placeholder once.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir "$tmp/bin"
cat > "$tmp/bin/az" <<'FAKE'
#!/usr/bin/env bash
echo "az $*" >> "$FAKE_LOG"
case "$*" in
  "deployment group show"*runnerRegistry*) echo "${FAKE_REGISTRY-aifacrx}" ;;
  "deployment group show"*runnerPlaceholderJob*) echo aif-runner-placeholder ;;
  "acr repository show"*"--query digest"*) echo sha256:abc ;;
  "acr repository show"*) [ -n "${FAKE_TAG_EXISTS:-}" ] || [ -f "$FAKE_LOG.built" ] ;;
  "acr build"*) touch "$FAKE_LOG.built" ;;
  "containerapp job execution list"*) echo "${FAKE_RUNS:-0}" ;;
esac
FAKE
chmod +x "$tmp/bin/az"
export PATH="$tmp/bin:$PATH" FAKE_LOG="$tmp/log"

img=$("$here/runner.sh" image rg dep 2>/dev/null)
[ "$img" = "aifacrx.azurecr.io/aif-runner@sha256:abc" ] || fail "image: $img"
grep -q '^az acr build -r aifacrx -t aif-runner:[0-9a-f]\{12\} ' "$tmp/log" || fail "no build for a missing tag"

: > "$tmp/log"; rm -f "$tmp/log.built"
FAKE_TAG_EXISTS=1 "$here/runner.sh" image rg dep >/dev/null
grep -q 'acr build' "$tmp/log" && fail "built although the tag exists"

(FAKE_REGISTRY= "$here/runner.sh" image rg dep 2>/dev/null) && fail "no registry accepted"

: > "$tmp/log"
"$here/runner.sh" placeholder rg dep | grep -q started || fail "placeholder not started"
grep -q '^az containerapp job start -g rg -n aif-runner-placeholder' "$tmp/log" || fail "start call"
: > "$tmp/log"
FAKE_RUNS=1 "$here/runner.sh" placeholder rg dep | grep -q 'already registered' || fail "second placeholder run"
grep -q 'job start' "$tmp/log" && fail "placeholder started twice"
echo ok

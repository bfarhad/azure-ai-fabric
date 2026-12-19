#!/usr/bin/env bash
# start.sh against fake config.sh and run.sh: the token stays out of argv, one job per container, the agent removes itself.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir "$tmp/azp"
cat > "$tmp/azp/config.sh" <<'FAKE'
#!/usr/bin/env bash
echo "config $* token=${VSTS_AGENT_INPUT_TOKEN:-unset}" >> "$FAKE_LOG"
FAKE
printf '#!/usr/bin/env bash\necho "run $*" >> "$FAKE_LOG"\n' > "$tmp/azp/run.sh"
chmod +x "$tmp/azp/config.sh" "$tmp/azp/run.sh"
export AZP_DIR="$tmp/azp" FAKE_LOG="$tmp/log" AZP_URL=https://dev.azure.com/org AZP_POOL=aif-agents AZP_TOKEN=secret-value AZP_AGENT_NAME=agent-1

"$here/start.sh"
grep -q '^run --once$' "$tmp/log" || fail "no run --once"
grep -q '^config .*--agent agent-1 .*token=secret-value$' "$tmp/log" || fail "token not passed through the environment"
grep '^config' "$tmp/log" | sed 's/ token=.*//' | grep -q secret-value && fail "token on argv"
grep -q '^config remove --unattended --auth pat' "$tmp/log" || fail "agent not removed after the job"

: > "$tmp/log"
AZP_PLACEHOLDER=1 "$here/start.sh"
grep -q '^run' "$tmp/log" && fail "placeholder must not run a job"
grep -q '^config remove' "$tmp/log" && fail "placeholder must stay registered"

(AZP_TOKEN= "$here/start.sh" 2>/dev/null) && fail "missing token accepted"
echo ok

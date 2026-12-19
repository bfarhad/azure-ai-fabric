#!/usr/bin/env bash
# Entrypoint of the runner container. Registers one agent in AZP_POOL, runs one job and removes the agent again,
# so the pool does not fill up with dead agents. AZP_PLACEHOLDER=1 only registers: it makes the pool selectable.
set -euo pipefail
: "${AZP_URL:?}" "${AZP_POOL:?}" "${AZP_TOKEN:?}"
# the token goes in through the environment, never on the command line (visible in ps)
export VSTS_AGENT_INPUT_TOKEN="$AZP_TOKEN"
cd "${AZP_DIR:-/azp}"
name=${AZP_AGENT_NAME:-$(hostname)}
./config.sh --unattended --url "$AZP_URL" --auth pat --pool "$AZP_POOL" --agent "$name" --work _work --replace --acceptTeeEula
[ "${AZP_PLACEHOLDER:-}" != 1 ] || exit 0
trap './config.sh remove --unattended --auth pat || true' EXIT
./run.sh --once

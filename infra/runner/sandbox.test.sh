#!/usr/bin/env bash
# infra/runner/sandbox.sh in a plain ubuntu:24.04 container (needs Docker): SandboxTests in fabric/tests/test_tools.py
# run as the runner user, their commands as the command user. Run: infra/runner/sandbox.test.sh
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
docker run --rm -v "$root:/src:ro" ubuntu:24.04 bash -euc '
  apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates git python3 sudo >/dev/null
  useradd --create-home --uid 1001 azp
  /src/infra/runner/sandbox.sh azp aif-cmd
  cp -r /src/fabric /home/azp/fabric && chown -R azp /home/azp/fabric
  su azp -c "cd /home/azp/fabric && AIF_SANDBOX_USER=aif-cmd python3 -m unittest -v tests.test_tools.SandboxTests tests.test_tools.CommandTests" 2>&1 | tail -20
  test "${PIPESTATUS[0]}" = 0
'
echo ok

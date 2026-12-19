#!/usr/bin/env bash
# Offline test of params.sh and outputs.sh (fake az, needs jq). Run: infra/scripts/scripts.test.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

export ORG_NAME='Acme Ltd' COUNTRY=PT ADO_ORG_ID=11111111-1111-1111-1111-111111111111 ADO_ORG_NAME=acme ADO_PROJECT=proj
export MONTHLY_BUDGET=300 BUDGET_EMAILS=' a@x.io, b@x.io ' TAGS='{"workload":"ai-fabric","project":"openline"}'
"$here/params.sh" "$tmp/p.json"
jq -e --arg d "$(date -u +%Y-%m-01)" '
  .parameters.organizationName.value == "Acme Ltd" and .parameters.industry.value == "technology"
  and .parameters.adoOrganizationName.value == "acme" and .parameters.monthlyBudget.value == 300
  and .parameters.budgetContactEmails.value == ["a@x.io","b@x.io"] and .parameters.budgetStartDate.value == $d
  and .parameters.tags.value.project == "openline" and .parameters.deployRunner.value == false and .parameters.runnerImage.value == "" and .parameters.runnerMaxExecutions.value == 2' "$tmp/p.json" >/dev/null || fail "parameters file"

# defaults: no budget, no federation, default tags
(unset MONTHLY_BUDGET BUDGET_EMAILS TAGS ADO_ORG_ID ADO_ORG_NAME ADO_PROJECT
 "$here/params.sh" "$tmp/d.json"
 jq -e '.parameters.monthlyBudget.value == 0 and .parameters.budgetContactEmails.value == [] and .parameters.tags.value == {workload:"ai-fabric"}' "$tmp/d.json" >/dev/null) || fail "defaults"

# the runner: DEPLOY_RUNNER is the pipeline boolean (True or False)
(DEPLOY_RUNNER=True RUNNER_IMAGE=r.io/aif-runner@sha256:abc RUNNER_MAX_EXECUTIONS=3 "$here/params.sh" "$tmp/r.json")
jq -e '.parameters.deployRunner.value == true and .parameters.runnerImage.value == "r.io/aif-runner@sha256:abc" and .parameters.runnerMaxExecutions.value == 3' "$tmp/r.json" >/dev/null || fail "runner parameters"

# bad input is refused
(MONTHLY_BUDGET=5 BUDGET_EMAILS= "$here/params.sh" "$tmp/x.json" 2>/dev/null) && fail "budget without emails accepted"
(TAGS='[1]' "$here/params.sh" "$tmp/x.json" 2>/dev/null) && fail "non-object tags accepted"
(MONTHLY_BUDGET=ten "$here/params.sh" "$tmp/x.json" 2>/dev/null) && fail "non-numeric budget accepted"
(RUNNER_MAX_EXECUTIONS=two "$here/params.sh" "$tmp/x.json" 2>/dev/null) && fail "non-numeric runner count accepted"

# outputs.sh: prints the names, never the connection string
mkdir "$tmp/bin"
cat > "$tmp/bin/az" <<'FAKE'
#!/usr/bin/env bash
cat <<'JSON'
{"foundryResourceName":{"value":"aif-foundry-x"},"foundryEndpoint":{"value":"https://aif-foundry-x.services.ai.azure.com/anthropic"},
 "projectName":{"value":"aif-project"},"deploymentNames":{"value":["claude-sonnet","claude-opus"]},"keyVaultName":{"value":"aifkvx"},
 "grafanaEndpoint":{"value":""},"tenantId":{"value":"t"},"subscriptionId":{"value":"s"},
 "appInsightsConnectionString":{"value":"InstrumentationKey=SECRET"},
 "identities":{"value":[{"role":"groom","clientId":"c1","principalId":"p1"},{"role":"spec","clientId":"c2","principalId":"p2"}]}}
JSON
FAKE
chmod +x "$tmp/bin/az"
out=$(PATH="$tmp/bin:$PATH" "$here/outputs.sh" rg dep)
grep -qx 'deploymentNames = claude-sonnet,claude-opus' <<<"$out" || fail "deploymentNames line"
grep -qx 'identity.spec.clientId = c2' <<<"$out" || fail "identity line"
grep -q 'SECRET\|InstrumentationKey' <<<"$out" && fail "connection string printed"
echo "ok"

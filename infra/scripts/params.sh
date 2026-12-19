#!/usr/bin/env bash
# Write an ARM parameters file for infra/main.bicep from environment variables.
# Usage: params.sh <output-file>
# Needs: ORG_NAME COUNTRY. Optional: INDUSTRY ADO_ORG_ID ADO_ORG_NAME ADO_PROJECT MONTHLY_BUDGET BUDGET_EMAILS (comma
# separated) TAGS (JSON object) DEPLOY_RUNNER (True or False) RUNNER_IMAGE (registry@sha256:...) RUNNER_MAX_EXECUTIONS RUNNER_LOC (region of the runner, empty: the template location). The budget start is the first day of the current month.
set -euo pipefail
out=${1:?usage: params.sh <output-file>}
: "${ORG_NAME:?}" "${COUNTRY:?}"
TAGS=${TAGS:-'{"workload":"ai-fabric"}'}
MONTHLY_BUDGET=${MONTHLY_BUDGET:-0}
RUNNER_MAX_EXECUTIONS=${RUNNER_MAX_EXECUTIONS:-2}
jq -e 'type == "object"' <<<"$TAGS" >/dev/null || { echo "TAGS must be a JSON object" >&2; exit 1; }
[[ "$MONTHLY_BUDGET" =~ ^[0-9]+$ ]] || { echo "MONTHLY_BUDGET must be a whole number" >&2; exit 1; }
[[ "$RUNNER_MAX_EXECUTIONS" =~ ^[0-9]+$ ]] || { echo "RUNNER_MAX_EXECUTIONS must be a whole number" >&2; exit 1; }
# the template skips the budget without recipients; fail instead of dropping it silently
{ [ "$MONTHLY_BUDGET" -eq 0 ] || [ -n "${BUDGET_EMAILS:-}" ]; } || { echo "MONTHLY_BUDGET needs BUDGET_EMAILS" >&2; exit 1; }

umask 077
jq -n --arg org "$ORG_NAME" --arg cc "$COUNTRY" --arg ind "${INDUSTRY:-technology}" \
  --arg aid "${ADO_ORG_ID:-}" --arg aname "${ADO_ORG_NAME:-}" --arg aproj "${ADO_PROJECT:-}" \
  --argjson budget "$MONTHLY_BUDGET" --arg mails "${BUDGET_EMAILS:-}" --arg start "$(date -u +%Y-%m-01)" --argjson tags "$TAGS" \
  --arg run "${DEPLOY_RUNNER:-False}" --arg image "${RUNNER_IMAGE:-}" --argjson max "$RUNNER_MAX_EXECUTIONS" --arg rloc "${RUNNER_LOC:-}" '
  {"$schema":"https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#","contentVersion":"1.0.0.0",
   parameters:{organizationName:{value:$org},countryCode:{value:$cc},industry:{value:$ind},
    adoOrganizationId:{value:$aid},adoOrganizationName:{value:$aname},adoProjectName:{value:$aproj},
    monthlyBudget:{value:$budget},budgetContactEmails:{value:($mails | split(",") | map(gsub("\\s"; "")) | map(select(length > 0)))},
    budgetStartDate:{value:$start},tags:{value:$tags},deployRunner:{value:($run | ascii_downcase == "true")},runnerImage:{value:$image},runnerLocation:{value:$rloc},runnerMaxExecutions:{value:$max}}}' > "$out"

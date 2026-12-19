#!/usr/bin/env bash
# Print the non-secret outputs of a deployment as "name = value" lines, to fill the variable group `ai-fabric`.
# Usage: outputs.sh <resource-group> <deployment-name>
# The Application Insights connection string (also an output) is deliberately not printed.
set -euo pipefail
rg=${1:?usage: outputs.sh <resource-group> <deployment-name>}
name=${2:?usage: outputs.sh <resource-group> <deployment-name>}
az deployment group show -g "$rg" -n "$name" --query properties.outputs -o json | jq -r '
  def v: .value;
  "foundryResourceName = \(.foundryResourceName | v)",
  "foundryEndpoint = \(.foundryEndpoint | v)",
  "projectName = \(.projectName | v)",
  "deploymentNames = \(.deploymentNames | v | join(","))",
  "keyVaultName = \(.keyVaultName | v)",
  "grafanaEndpoint = \(.grafanaEndpoint | v)",
  "tenantId = \(.tenantId | v)",
  "subscriptionId = \(.subscriptionId | v)",
  (.identities | v | .[] | "identity.\(.role).clientId = \(.clientId)")'

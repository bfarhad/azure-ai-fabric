#!/usr/bin/env bash
# Deploy the AI fabric infrastructure.
# Usage: infra/scripts/deploy.sh <resource-group> <location> [parameters-file]
# Requires: Azure CLI, logged in (az login), with Owner on the resource group (role assignments are created).
set -euo pipefail

RG="${1:?usage: deploy.sh <resource-group> <location> [parameters-file]}"
LOCATION="${2:?usage: deploy.sh <resource-group> <location> [parameters-file]}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARAMS="${3:-$HERE/../main.bicepparam}"

[ -f "$PARAMS" ] || { echo "Parameters file not found: $PARAMS (copy main.example.bicepparam to main.bicepparam)"; exit 1; }

echo "Registering resource providers (no-op if already registered)"
for ns in Microsoft.CognitiveServices Microsoft.SaaS Microsoft.ManagedIdentity Microsoft.OperationalInsights \
          Microsoft.Insights Microsoft.KeyVault Microsoft.Dashboard Microsoft.Consumption; do
  az provider register --namespace "$ns" --only-show-errors >/dev/null
done

az group create --name "$RG" --location "$LOCATION" --only-show-errors >/dev/null

az deployment group create \
  --resource-group "$RG" \
  --name "ai-fabric-$(date +%Y%m%d%H%M%S)" \
  --template-file "$HERE/../main.bicep" \
  --parameters "$PARAMS" \
  --query properties.outputs \
  --output json

echo
echo "Deployed. Next: infra/scripts/create-variable-group.sh $RG"

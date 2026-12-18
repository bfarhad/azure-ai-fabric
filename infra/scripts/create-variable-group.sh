#!/usr/bin/env bash
# Create (or update) the Azure DevOps variable group `ai-fabric` from the latest deployment outputs.
# Usage: infra/scripts/create-variable-group.sh <resource-group> <ado-org-url> <ado-project> [group-name]
# Requires: Azure CLI with the azure-devops extension (az extension add --name azure-devops), logged in.
# The GITHUB_TOKEN secret is NOT created here. Add it in the Azure DevOps UI (or link it to Key Vault).
set -euo pipefail

RG="${1:?usage: create-variable-group.sh <resource-group> <ado-org-url> <ado-project> [group-name]}"
ORG="${2:?missing Azure DevOps organization URL}"
PROJECT="${3:?missing Azure DevOps project}"
GROUP="${4:-ai-fabric}"

DEPLOYMENT=$(az deployment group list -g "$RG" --query "sort_by([?starts_with(name,'ai-fabric-')],&properties.timestamp)[-1].name" -o tsv)
[ -n "$DEPLOYMENT" ] || { echo "No ai-fabric deployment found in $RG"; exit 1; }
OUT() { az deployment group show -g "$RG" -n "$DEPLOYMENT" --query "properties.outputs.$1.value" -o tsv; }

RESOURCE=$(OUT foundryResourceName)
DEPLOYS=$(az deployment group show -g "$RG" -n "$DEPLOYMENT" --query "properties.outputs.deploymentNames.value" -o tsv)
SONNET=$(echo "$DEPLOYS" | grep -i sonnet | head -1 || true)
OPUS=$(echo "$DEPLOYS" | grep -i opus | head -1 || true)
HAIKU=$(echo "$DEPLOYS" | grep -i haiku | head -1 || true)

VARS=(
  "REPO_PROVIDER=auto"
  "FOUNDRY_RESOURCE=$RESOURCE"
  "SONNET_DEPLOYMENT=${SONNET:-}"
  "OPUS_DEPLOYMENT=${OPUS:-}"
  "HAIKU_DEPLOYMENT=${HAIKU:-}"
  "MODEL_GROOM=sonnet" "MODEL_SPEC=opus" "MODEL_IMPLEMENT=sonnet" "MODEL_REVIEW=sonnet"
  "DEFAULT_BRANCH=main"
  "AGENT_PIPELINE_NAME=ai-fabric-agent"
  "MAX_CONCURRENT=1"
  "GROOM_AUTO_PROMOTE=false"
  "GROOM_MAX_SPEC_QUEUE=2"
  "DRY_RUN=true"
)

# Never overwrite an existing group's values silently: create it, or add only the missing variables.
ID=$(az pipelines variable-group list --org "$ORG" --project "$PROJECT" --group-name "$GROUP" --query "[0].id" -o tsv 2>/dev/null || true)
if [ -z "$ID" ]; then
  az pipelines variable-group create --org "$ORG" --project "$PROJECT" --name "$GROUP" \
    --authorize true --variables "${VARS[@]}" --output none
  echo "Created variable group '$GROUP' (DRY_RUN=true: agents will only log what they would do)."
else
  existing=$(az pipelines variable-group variable list --org "$ORG" --project "$PROJECT" --group-id "$ID" --query "keys(@)" -o tsv)
  for kv in "${VARS[@]}"; do
    k="${kv%%=*}"; v="${kv#*=}"
    if ! grep -qx "$k" <<<"$existing"; then
      az pipelines variable-group variable create --org "$ORG" --project "$PROJECT" --group-id "$ID" --name "$k" --value "$v" --output none
      echo "added $k"
    fi
  done
  echo "Variable group '$GROUP' already existed: only missing variables were added."
fi
echo
echo "Next: add the secret GITHUB_TOKEN to the group if your code lives in GitHub, then set DRY_RUN=false when ready."

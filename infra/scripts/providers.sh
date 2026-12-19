#!/usr/bin/env bash
# Register the resource providers the template needs. Used by deploy.sh and by infra/pipelines/deploy-infra.yml.
# Microsoft.SaaS is often not registered, and the Claude deployments fail without it. --wait: the deployment
# must not start before the registration is done.
set -euo pipefail
for ns in Microsoft.CognitiveServices Microsoft.SaaS Microsoft.ManagedIdentity Microsoft.OperationalInsights \
          Microsoft.Insights Microsoft.KeyVault Microsoft.Dashboard Microsoft.Consumption; do
  az provider register --namespace "$ns" --wait --only-show-errors >/dev/null
done

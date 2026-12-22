#!/usr/bin/env bash
# Runner image and placeholder agent, run by deploy-infra.yml after a deployment with deployRunner, so nothing is built
# or started from a laptop.
# Usage: runner.sh image <resource-group> <deployment>
#          Prints the runner image by digest. Builds it in the runner registry first when its tag is missing; the tag is
#          a hash of infra/runner/Dockerfile, start.sh and sandbox.sh, so a changed file builds a new image and an unchanged one none.
#        runner.sh placeholder <resource-group> <deployment>
#          Starts the placeholder job when it never ran successfully. A second start is harmless (same agent name).
set -euo pipefail
cmd=${1:?usage: runner.sh image|placeholder <resource-group> <deployment>}
rg=${2:?missing resource group}
dep=${3:?missing deployment name}
runner_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../runner" && pwd)"
out() { az deployment group show -g "$rg" -n "$dep" --query "properties.outputs.$1.value" -o tsv; }

case "$cmd" in
  image)
    registry=$(out runnerRegistry)
    [ -n "$registry" ] || { echo "deployment $dep has no runner registry: deployRunner and deployKeyVault must be true" >&2; exit 1; }
    tag=$(cat "$runner_dir/Dockerfile" "$runner_dir/start.sh" "$runner_dir/sandbox.sh" | shasum -a 256 | cut -c1-12)
    if ! az acr repository show -n "$registry" --image "aif-runner:$tag" -o none 2>/dev/null; then
      echo "building aif-runner:$tag in $registry" >&2
      az acr build -r "$registry" -t "aif-runner:$tag" "$runner_dir" --only-show-errors -o none >&2
    fi
    digest=$(az acr repository show -n "$registry" --image "aif-runner:$tag" --query digest -o tsv)
    [ -n "$digest" ] || { echo "no digest for aif-runner:$tag" >&2; exit 1; }
    echo "$registry.azurecr.io/aif-runner@$digest"
    ;;
  placeholder)
    job=$(out runnerPlaceholderJob)
    [ -n "$job" ] || { echo "deployment $dep has no placeholder job" >&2; exit 1; }
    done_runs=$(az containerapp job execution list -g "$rg" -n "$job" --query "length([?properties.status=='Succeeded'])" -o tsv)
    if [ "${done_runs:-0}" -gt 0 ]; then
      echo "placeholder agent already registered"
    else
      az containerapp job start -g "$rg" -n "$job" --only-show-errors -o none
      echo "placeholder job $job started: the agent appears in the pool within a few minutes"
    fi
    ;;
  *) echo "unknown command $cmd" >&2; exit 1 ;;
esac

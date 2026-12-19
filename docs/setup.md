# Setup guide

Names such as `aif-spec` are defaults; use your own, as long as they match everywhere. Replace every
`YOUR_...` placeholder.

## 1. Deploy the infrastructure

Prerequisites: Azure CLI, Owner on the target resource group (role assignments are created), and a
subscription type that supports Claude on Microsoft Foundry. Check the current Microsoft documentation for
supported subscriptions and regions.

```bash
cp infra/main.example.bicepparam infra/main.bicepparam   # git-ignored
# edit: organizationName, countryCode, industry must describe your real organization;
# Anthropic models on Foundry require them.
infra/scripts/deploy.sh my-ai-fabric-rg swedencentral
```

The template creates a Foundry account and project, Claude deployments, a managed identity per role with the
*Foundry User* role on the account, Log Analytics and Application Insights, and optionally Key Vault, Managed
Grafana and a budget. Check the model names and versions in `main.bicep` against the Foundry model catalog
before you deploy; they change over time.

Or deploy from Azure DevOps: create a pipeline from `infra/pipelines/deploy-infra.yml` and run it with
`whatIfOnly` true first. Parameters: `serviceConnection` (default `aif-infra`, Owner on the subscription),
`resourceGroup`, `location`, `organizationName`, `countryCode`, `industry`, the three `ado*` values below,
`monthlyBudget` with `budgetContactEmails` (comma separated), and `tags` (a JSON object, for Cost Management
filters). A real run prints the values for the variable group (`infra/scripts/outputs.sh`).

To create the federated credentials in the same deployment, also set `adoOrganizationId`,
`adoOrganizationName` and `adoProjectName` in the parameters file. Otherwise add them by hand in step 2.

## 2. Azure DevOps

**Service connections** (Project settings, Service connections, Azure Resource Manager, Workload identity
federation, *manual*): create one per role, named `aif-groom`, `aif-spec`, `aif-implement`, `aif-review`. For
each, use the matching managed identity's client id (from the deployment outputs), your tenant id and
subscription id. The issuer and subject Azure DevOps shows must match the federated credential on the identity:

- issuer: `https://vstoken.dev.azure.com/<organization-id>`
- subject: `sc://<organization>/<project>/<connection-name>`

Uncheck "Grant access permission to all pipelines" and authorize only the three fabric pipelines.

**Variable group.**

```bash
az extension add --name azure-devops
infra/scripts/create-variable-group.sh my-ai-fabric-rg https://dev.azure.com/YOUR_ORG YOUR_PROJECT
```

If your code is on GitHub, add the secret `GITHUB_TOKEN` to the group: a fine-grained token limited to that
repository with Contents and Pull requests write access. Prefer linking the group to Key Vault.

**GitHub service connection** (only if you reference the fabric repository from GitHub): Project settings,
Service connections, GitHub. Put its name in `endpoint:` in the consumer pipelines.

## 3. Add the fabric to your code repository

Copy from `consumer-template/`:

- `ai-fabric-dispatch.yml`, `ai-fabric-groom.yml`, `ai-fabric-agent.yml` into the repository root
- `AGENTS.md` (edit it: build, test and lint commands, conventions)

Edit the `resources.repositories` block (owner, endpoint, pinned tag) and the service connection names. Create
three pipelines from the files, named `ai-fabric-dispatch`, `ai-fabric-groom`, `ai-fabric-agent`.

## 4. Permissions to check

| Who | Needs | Why |
|---|---|---|
| Project Build Service identity | Queue builds on the three pipelines | The dispatcher queues the agent pipeline. |
| Project Build Service identity | Edit work items (Boards area permissions) | Claim, tag, comment, change state. |
| Azure Repos only: Project Build Service | Contribute, Create branch, Contribute to pull requests on the repository | The runner pushes and opens pull requests. |
| Default branch | Branch policy: minimum reviewers, build validation | Agents cannot merge, and neither can anyone without review. |

If a call fails with 401 or 403, the run log names the URL; grant the missing permission.

## 5. OpenSpec and first run

```bash
npx @fission-ai/openspec init     # in your code repository
```

Create a Backlog item with a clear goal and acceptance criteria. Run `ai-fabric-groom` manually. With
`DRY_RUN=true` the log shows what would be written. When you are happy, set `DRY_RUN=false`, then move the
item to *Spec needed* yourself and run `ai-fabric-dispatch`.

## Self-hosted runner on Container Apps Jobs (optional)

Microsoft-hosted agents wait when the hosted parallel job is busy, and the agent VM of openline is for another
workload. The runner in [infra/runner](runner/) is a container that Container Apps starts per queued job. KEDA
counts the queue of the pool, up to `runnerMaxExecutions` (default 3) at once, and scales to zero when it is empty.

Prerequisites: the infrastructure of step 1 with `deployKeyVault` true and `adoOrganizationName` set.

1. In Azure DevOps, create the agent pool `aif-agents` (Organization settings, Agent pools, Add pool, self-hosted).
2. Create a personal access token with scope **Agent Pools: read and manage**. Add it to the fabric Key Vault as the
   secret `azp-token` (Key Vault, Secrets, Generate/Import). Keep it: KEDA reads the queue with it and every runner
   registers with it. Rotate it by adding a new version of the secret and revoking the old token.
3. Deploy the registry and the environment: run the infrastructure pipeline (`deploy-infra.yml`) with `deployRunner`
   = true and an empty `runnerImage`. No runner job is created yet, because the image does not exist.
4. Build the image in the registry (`<registry>` is the one `az acr list -g <rg> --query "[0].name" -o tsv` shows):
   ```bash
   az acr build -r <registry> -t aif-runner:0.1.0 infra/runner
   az acr repository show -n <registry> --image aif-runner:0.1.0 --query digest -o tsv
   ```
5. Deploy again (the same pipeline) with `deployRunner` = true and `runnerImage` = `<registry>.azurecr.io/aif-runner@sha256:<digest>`.
   The runner pins the image by digest, never by a tag.
6. Start the placeholder job once (`az containerapp job start -g <rg> -n aif-runner-placeholder`, or Start in the
   portal). It registers one agent in `aif-agents`, so the pool can be picked in YAML. The placeholder never runs jobs.
7. Point the consumer pipelines at the pool by adding `poolName: aif-agents` to each `template:` call in
   `ai-fabric-dispatch.yml`, `ai-fabric-groom.yml` and `ai-fabric-agent.yml`.

Limits and cost:

- Each concurrent run needs a **self-hosted parallel job** in the organization (Organization settings, Parallel jobs).
  Without it, runs wait in the queue.
- The runner has no Docker daemon. Tests that start containers cannot run in it.
- You pay for the vCPU and memory of each job run (2 vCPU and 4 GiB, up to 1 hour each) and for the registry (Basic
  tier). Idle time with zero jobs costs no compute; check the current prices in the Azure pricing calculator.

## Terraform instead of Bicep

Not included. The Foundry resources use API features that the `azurerm` provider did not support when this was
written, so a Terraform version would use the `azapi` provider; the Microsoft `azure-samples/claude` repository
shows one.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Deployment fails with `InvalidModelProviderData` | `organizationName`, `countryCode` or `industry` missing or wrong. |
| Marketplace or subscription error on Claude deployment | Subscription type or billing country not eligible; register `Microsoft.SaaS`. |
| `fabric checkout not found` | The repository resource alias must be `aifabric`. |
| Agent run fails to call the model | The role's identity lacks *Foundry User* on the account, or `FOUNDRY_RESOURCE` / deployment names are wrong. |
| Item stuck with `agent:claimed` | A run died; the dispatcher releases it after `CLAIM_TTL_MINUTES`, or remove the tag. |

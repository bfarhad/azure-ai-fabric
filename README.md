# AI fabric

An open, repository-agnostic development loop where **Azure Boards is the work queue** and AI agents do the
work: they groom the backlog, write specs, implement approved specs and review pull requests. Humans stay in
charge of every decision that matters: approving a spec, merging a pull request, releasing.

It works with code in **Azure Repos Git or GitHub**, in any language. You install it by adding three small
pipeline files and one variable group to your repository. Nothing else in your repository changes.

> Status: early release. The Python code and Bicep template are tested offline; the pipeline YAML and the
> agent runtime have not been run against a live Azure DevOps organization or Foundry deployment by the author.
> Start with `DRY_RUN=true` (the default the setup script writes).

## The process in one picture

```
 Backlog ──groom──▶ Spec needed ──spec agent──▶ Spec review ──human approves──▶ Ready to build
    ▲                                                                                 │
    │                                                                      implement agent
    │                                                                                 ▼
 Merged ◀──human merges── PR review ◀──────────── review agent comments ────────── In progress
```

| Step | Who | What happens |
|---|---|---|
| 1. Groom | groom agent | Reviews Backlog items. Adds a comment and a tag: ready, needs info, too big, duplicate or stale. Optionally promotes a few ready items. |
| 2. Spec | spec agent | Writes an [OpenSpec](https://github.com/Fission-AI/OpenSpec) change (`openspec/changes/wi-<id>/`) and opens a pull request. |
| 3. Approve | **human** | Reviews and merges the spec pull request, then moves the item to *Ready to build*. |
| 4. Implement | implement agent | Implements the spec on a branch, runs the project's tests, opens a pull request linked with `AB#<id>`. |
| 5. Review | review agent | Comments on the pull request. Advisory only; it cannot approve or merge. |
| 6. Merge | **human** | Merges, and moves the item to *Merged* (or lets your Boards rules do it). The dispatcher picks the next item. |

Details: [docs/process.md](docs/process.md).

## What is in this repository

| Path | Purpose |
|---|---|
| `fabric/` | The runtime: Python scripts, agents built with Microsoft Agent Framework (Claude on Foundry as the model), their prompts and tool allowlists, pipeline templates, tests. |
| `consumer-template/` | The three pipeline files and an `AGENTS.md` to copy into the repository you want agents to work on. |
| `infra/` | Bicep for Microsoft Foundry with Claude deployments, one managed identity per role, monitoring, optional Key Vault, Grafana and budget. Plus deploy scripts. |
| `docs/` | Setup guide, process, variable reference, security model. |

## Quick start

1. Deploy the infrastructure: [docs/setup.md](docs/setup.md#1-deploy-the-infrastructure).
2. Create the service connections and the variable group: [docs/setup.md](docs/setup.md#2-azure-devops).
3. Copy `consumer-template/*` into your code repository, fill in the placeholders, create three pipelines.
4. Add `openspec/` to the repository (`npx @fission-ai/openspec init`) and edit `AGENTS.md`.
5. Create a Boards item in *Backlog*, wait for grooming, and watch the dry-run logs. Then set `DRY_RUN=false`.

## Design principles

- **Boards is the source of truth.** State, tags and comments on work items are the only coordination state. No database.
- **One item, one specification, one pull request.** Small, reviewable, traceable by `AB#<id>`.
- **Agents never hold credentials for your repository.** The runner pushes and opens the pull request after
  checking the diff against a path guard. The agent process runs with a scrubbed environment.
- **Least privilege per role.** Each role has its own managed identity and service connection.
- **Humans gate what matters.** Spec approval and merge are human actions; branch policies enforce it.
- **Cheap to stop.** `DRY_RUN`, `MAX_CONCURRENT`, a spec-queue cap, turn limits and timeouts bound every run.

## Requirements

- An Azure DevOps organization with Boards and Pipelines, and an Azure subscription.
- Claude models on Microsoft Foundry. Availability depends on your subscription type and region: check the
  current Microsoft documentation before you start.
- Python 3.12 on the pipeline agent (on Microsoft-hosted `ubuntu-latest`). Each run installs
  `fabric/requirements.txt` (Microsoft Agent Framework, the Anthropic SDK, Azure Identity) pinned by hash.

## License

Apache License 2.0. See [LICENSE](LICENSE). Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
Security issues: see [SECURITY.md](SECURITY.md).

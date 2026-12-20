# Variable group reference

All behaviour is configured through one Azure DevOps variable group, named `ai-fabric` by default. Every
variable is optional unless marked required. A variable that is missing or still looks like `$(NAME)` falls
back to its default. Because settings live in the group, the same pipeline files work in any repository.

## Connection and repository

| Variable | Default | Meaning |
|---|---|---|
| `REPO_PROVIDER` | auto | `azuredevops` or `github`. Auto-detected from the pipeline's repository type. |
| `GITHUB_TOKEN` | none | **Secret.** Required when the code repository is on GitHub. Needs contents and pull requests write access to that repository only. |
| `ADO_ORG_URL`, `ADO_PROJECT` | current org and project | Override only to run against a different project. |
| `ADO_PAT` | none | **Secret.** Use instead of the pipeline's access token if you must (not recommended). |
| `DEFAULT_BRANCH` | `main` | Base branch for agent branches and pull requests. |
| `AGENT_PIPELINE_NAME` | `ai-fabric-agent` | Pipeline the dispatcher queues for each work item. |

## Boards model

| Variable | Default |
|---|---|
| `STATE_BACKLOG` | `Backlog` |
| `STATE_SPEC_NEEDED` | `Spec needed` |
| `STATE_SPEC_REVIEW` | `Spec review` |
| `STATE_READY` | `Ready to build` |
| `STATE_IN_PROGRESS` | `In progress` |
| `STATE_PR_REVIEW` | `PR review` |
| `STATE_MERGED` | `Merged` |
| `STATE_BLOCKED` | `Blocked` |
| `WORK_ITEM_TYPES` | `Task,User Story,Product Backlog Item,Bug,Issue` |
| `AREA_PATH` | all | Only handle items under this area path. |
| `SCOPE_TAGS` | none | Comma list; an item must carry every tag listed. |
| `TAG_CLAIMED`, `TAG_REVIEWED`, `TAG_GROOMED`, `TAG_NEEDS_INFO`, `TAG_TOO_BIG` | `agent:claimed`, `agent:reviewed`, `agent:groomed`, `agent:needs-info`, `agent:too-big` |

The states must exist in your process template. Rename them here instead of renaming your states.

## Dispatch

| Variable | Default | Meaning |
|---|---|---|
| `MAX_CONCURRENT` | `1` | Items in progress at once. |
| `CLAIM_TTL_MINUTES` | `90` | A claim with no activity for this long is released. |
| `DRY_RUN` | `false` | `true` logs every write instead of doing it. Start here. |

## Backlog grooming (task cleaning)

| Variable | Default | Meaning |
|---|---|---|
| `GROOM_MAX_ITEMS` | `15` | Items reviewed per run. |
| `GROOM_AUTO_PROMOTE` | `false` | Move items judged `ready` from Backlog to Spec needed. |
| `GROOM_MAX_SPEC_QUEUE` | `2` | Cap on items in Spec needed plus Spec review, so grooming cannot flood the queue. |
| `GROOM_SET_PRIORITY` | `false` | Write the suggested priority. |
| `GROOM_CREATE_CHILDREN` | `false` | Create child tasks for items judged `too_big`. |
| `CHILD_WORK_ITEM_TYPE` | `Task` | Type for those children. |

## Models

| Variable | Default | Meaning |
|---|---|---|
| `FOUNDRY_RESOURCE` | none | Foundry resource name (output of the infra deployment). |
| `SONNET_DEPLOYMENT`, `OPUS_DEPLOYMENT`, `HAIKU_DEPLOYMENT` | none | Deployment names, one per model tier you use. |
| `MODEL_GROOM`, `MODEL_SPEC`, `MODEL_IMPLEMENT`, `MODEL_REVIEW` | `sonnet`, `opus`, `sonnet`, `sonnet` | Tier per role (`sonnet`, `opus`, `haiku`), or a deployment name. |
| `MODEL_IMPLEMENT_BY_TAG` | empty | Implement model by work item tag, `tag=model` pairs, comma-separated; the first tag the item has wins, otherwise `MODEL_IMPLEMENT`. Example: `risk:high=opus,area:infra=claude-sonnet` |
| `MAX_TURNS_<ROLE>` | 12, 40, 80, 40 | Turn limit per run. |
| `TIMEOUT_MINUTES_<ROLE>` | 15, 30, 45, 25 | Hard time limit per run. |
| `MAX_TOKENS_<ROLE>` | 300000, 1000000, 3000000, 1000000 | Input plus output tokens per run (groom, spec, implement, review); the run stops when it is used up. |
| `MAX_TOOL_CALLS` | `200` | Tool calls per run, experts included. |
| `MAX_FILES_CHANGED` | `40` | Files one run may write or edit. |
| `MAX_WRITE_BYTES` | `200000` | Largest file one write or edit may produce. |
| `AGENT_EXTRA_TOOLS_<ROLE>` | none | Extra tools, comma separated, in the syntax of `fabric/agents/*.tools`: `Bash(npm test:*)` allows commands whose argv starts with `npm test`. |
| `AGENT_PASS_ENV` | none | Extra environment variable names the agent's commands may see. Credentials (`SYSTEM_ACCESSTOKEN`, `GITHUB_TOKEN`, `ADO_*`, `AZURE_*`) are never passed, even if listed. |
| `GUARD_DENY` | none | Extra path globs agents may never change. |

## Not variables

Service connection names cannot come from variables in Azure Pipelines YAML. They are literals in your three
pipeline files (see `consumer-template/`).

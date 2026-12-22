# Security model

## Threats this design addresses

| Threat | Mitigation |
|---|---|
| Prompt injection through a work item, comment or file | Task data is passed as a labelled data block; the agent has no credentials to misuse; the diff is checked by code, not by the model; humans merge. |
| Agent edits pipelines to grant itself more power | Path guard rejects changes to pipeline files, CI folders, `.ai-fabric/`, and the agent rules (`.claude/`, `CLAUDE.md`, `AGENTS.md`), so an agent cannot rewrite the prompts or the expert subagents of later runs. Protect the default branch with required review. |
| Credential theft from the environment | Commands the agent runs get a scrubbed environment: no `SYSTEM_ACCESSTOKEN`, `GITHUB_TOKEN`, PAT or Azure login, and a fresh empty `HOME`. On the Container Apps runner they also run as a separate OS user (`AGENT_COMMAND_USER`), so they cannot read the runner's tokens from `/proc`. Only the runner pushes. |
| Over-privileged identity | One managed identity per role; only *Foundry User* on the Foundry account; no stored keys (federated credentials; local key auth disabled by default). |
| Runaway cost | Concurrency cap, spec-queue cap, turn and time limits, optional budget alert. |
| Two dispatchers claim one item | Claim uses the work item revision as a lock. |

## Guardrails of the agent runtime

The agents are Microsoft Agent Framework agents with Claude on Foundry as the model. They act only through the tools
in `fabric/aif/tools.py`; every check below runs in code, before the action, whatever the model asks for.

| Threat | Control | Where | Test |
|---|---|---|---|
| Read or write outside the checkout | Path jail: relative paths only, no `..`, `realpath` must stay inside the checkout, symlinks that leave it are refused | `Workspace._path` | `PathJailTests` |
| Plant a git hook or point the remote at another host (the push token would follow) | `.git/` is off limits to the tools; the runner hashes `.git/config`, `info/`, `hooks/` and the identity of `.git` itself (inode, owner) before the run and refuses to push when they changed; the runner's git never runs hooks or an fsmonitor | `Workspace._path`, `gitutil.git_dir_digest`, `gitutil.SAFE` | `test_git_directory_is_off_limits`, `GitDigestTests` |
| Change pipelines, CI, agent rules | Writes obey the path guard and `GUARD_DENY` at tool time, and again on the real diff before the push | `Workspace._writable`, `run_agent.py` | `WriteGuardTests`, `GuardTests` |
| Spec role writes code, review role edits anything | Spec may write only `openspec/**`; review has no write or edit tool | role `.tools` files, `SPEC_ALLOW` | `test_spec_role_writes_only_openspec`, `test_review_role_has_no_write_tools` |
| Arbitrary commands, shell injection | No shell ever (`shell=False`, argv list); a command runs only when its argv starts with a prefix allowed for the role; a `*` in a prefix never matches `..` | `Workspace.run_command` | `CommandTests` |
| A command reuses the pipeline's credentials | Child environment is an allow list; credentials are never passed, even via `AGENT_PASS_ENV`; the Entra token is fetched once in-process and the Azure CLI login is cleared before the agent starts | `tools.scrubbed_env`, `agent.foundry_token` | `test_child_env_has_no_credentials`, `CommandEnvTests` |
| Secrets end up in the model, logs, PRs or Boards | Every tool result and the final text pass a redactor: the values of `SYSTEM_ACCESSTOKEN`, `GITHUB_TOKEN`, `ADO_PAT`, `AZP_TOKEN`, plus GitHub, JWT and Azure DevOps PAT shapes | `tools.redactor`, `agent.run` | `RedactionTests`, `test_tool_call_then_answer` |
| A command reads the runner's tokens from `/proc/<pid>/environ` or writes to `.git/` | With `AGENT_COMMAND_USER` set (the runner image sets `aif-cmd`), commands run as that user through `sudo`; it shares the checkout and the run's `HOME` through its group, but not `.git/` or the runner's processes. If the user cannot be used, the run fails instead of falling back | `tools.share`, `Workspace._argv`, `infra/runner/sandbox.sh` | `SandboxTests` (`infra/runner/sandbox.test.sh`), `CommandUserTests` |
| Hanging or flooding commands | Timeout per command (300 s), output capped (20 kB, head and tail kept) | `Workspace.run_command` | `test_timeout_and_output_cap` |
| Runaway run | Limits per run: turns (`MAX_TURNS_<ROLE>`), tool calls, tokens (`MAX_TOKENS_<ROLE>`), files changed, bytes per write, time (`TIMEOUT_MINUTES_<ROLE>` plus an outer timeout) | `agent.limits`, budget middleware, `Workspace` | `LimitTests`, `test_token_budget_stops_the_run` |
| An expert gets more power than the run | An expert gets the run's tools cut down to its own list, never more, and no expert tools | `agent.expert_tools` | `test_experts_get_the_intersection_of_tools`, `ExpertTests` |
| No trace of what the agent did | One log line per tool call: tool, redacted arguments, allowed or denied, duration | audit middleware in `agent._run` | `test_denied_write_reaches_the_model_and_changes_nothing` |

## What you must still do

- Enable branch policies on the default branch. Without them, the pull-request gate is only a convention.
- Review pull requests as you would from a new contributor. An AI review is advisory.
- Treat the variable group as sensitive: it controls the agents. Restrict who can edit it.
- Keep the fabric repository reference pinned to a tag you have reviewed.

## Known limits

- The path guard is on paths, not content. It cannot tell a harmless edit from a malicious one in an allowed file.
- The implementer can run the commands you allow it. Keep `AGENT_EXTRA_TOOLS_IMPLEMENT` short and specific.
- On Microsoft-hosted agents, or without `AGENT_COMMAND_USER`, commands run as the same OS user as the runner. A test
  the agent wrote (for example under `go test`) runs arbitrary code and can read other processes' files under `/proc`,
  where the runner's tokens are. Use the Container Apps runner, or create such a user on your own agents with
  `infra/runner/sandbox.sh`.
- Even as a separate user, commands can reach the network, and can read files that are readable by everyone on the
  agent. The redactor masks known secret values in what the model sees, but cannot stop code that sends data
  elsewhere. Keep `GITHUB_TOKEN` scoped to one repository, run on ephemeral agents, and protect the default branch.
  A network policy for commands is the next step.

Report vulnerabilities as described in [../SECURITY.md](../SECURITY.md).

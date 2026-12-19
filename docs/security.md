# Security model

## Threats this design addresses

| Threat | Mitigation |
|---|---|
| Prompt injection through a work item, comment or file | Task data is passed as a labelled data block; the agent has no credentials to misuse; the diff is checked by code, not by the model; humans merge. |
| Agent edits pipelines to grant itself more power | Path guard rejects changes to pipeline files, CI folders, `.ai-fabric/`, and the agent rules (`.claude/`, `CLAUDE.md`, `AGENTS.md`), so an agent cannot rewrite the prompts or the expert subagents of later runs. Protect the default branch with required review. |
| Credential theft from the environment | The agent process gets a scrubbed environment: no `SYSTEM_ACCESSTOKEN`, `GITHUB_TOKEN` or PAT. Only the runner pushes. |
| Over-privileged identity | One managed identity per role; only *Foundry User* on the Foundry account; no stored keys (federated credentials; local key auth disabled by default). |
| Runaway cost | Concurrency cap, spec-queue cap, turn and time limits, optional budget alert. |
| Two dispatchers claim one item | Claim uses the work item revision as a lock. |

## What you must still do

- Enable branch policies on the default branch. Without them, the pull-request gate is only a convention.
- Review pull requests as you would from a new contributor. An AI review is advisory.
- Treat the variable group as sensitive: it controls the agents. Restrict who can edit it.
- Keep the fabric repository reference pinned to a tag you have reviewed.

## Known limits

- The path guard is on paths, not content. It cannot tell a harmless edit from a malicious one in an allowed file.
- The implementer can run the commands you allow it. Keep `AGENT_EXTRA_TOOLS_IMPLEMENT` short and specific.
- Verify the Claude Code permission rule syntax in `fabric/agents/*.tools` against your installed version.

Report vulnerabilities as described in [../SECURITY.md](../SECURITY.md).

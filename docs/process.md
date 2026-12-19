# Process description

## Roles

| Role | Model tier (default) | Can read | Can change | Cannot |
|---|---|---|---|---|
| groom | sonnet | repository | nothing in the repository; Boards comments and tags | edit files |
| spec | opus | repository | files under `openspec/` only | touch code, pipelines, config |
| implement | sonnet | repository | files except the protected paths | edit pipelines or CI, push, merge |
| review | sonnet | repository, diff | nothing | approve, merge, edit |

The human is the fifth role: approve specs, merge pull requests, release.

## Boards states and tags

States: Backlog, Spec needed, Spec review, Ready to build, In progress, PR review, Merged, Blocked.
Names are configurable; see [variables.md](variables.md).

| Tag | Set by | Meaning |
|---|---|---|
| `agent:claimed` | dispatcher | An agent run is queued or running for this item. Removed when the run ends. |
| `agent:groomed` | groom | Already reviewed; skipped on later grooming runs. Remove it to groom again. |
| `agent:needs-info` | groom, runner | A human must answer or fix something. The dispatcher will not pick the item until you remove the tag. |
| `agent:too-big` | groom | Should be split. |
| `agent:reviewed` | review | The latest pull request has an AI review. Remove it to request another. |

## The loop

**Dispatch** (every 15 minutes by default). The dispatcher releases claims that went idle, counts items in
progress, and, if a slot is free, picks the next item in this order: PR review, Ready to build, Spec needed.
It claims an item by adding `agent:claimed` with an optimistic-concurrency check on the work item revision, so
two dispatchers cannot claim the same item, then queues the agent pipeline with the role and the work item id.

**Groom** (daily by default). For items in Backlog without `agent:groomed`, the groom agent returns a verdict as
JSON. The script posts it as a comment, adds tags, and, only if enabled, sets a priority, creates child tasks,
and promotes `ready` items to *Spec needed* while the spec queue is under its cap.

**Spec.** Branch `ai-spec/<id>-<slug>`. The agent writes `openspec/changes/wi-<id>/`. The runner rejects the
change if anything outside `openspec/` was touched, commits, pushes, opens a pull request, and moves the item
to *Spec review*.

**Implement.** Branch `ai/<id>-<slug>`; an existing branch is continued, so review feedback is addressed on the
same pull request. The agent works through `tasks.md` and runs the tests. The runner applies the path guard,
commits, pushes, opens (or updates) the pull request containing `AB#<id>`, and moves the item to *PR review*.

**Review.** The review agent reads the diff against the spec and posts one advisory comment. The item gets
`agent:reviewed`.

**Failure.** Any error posts a comment on the work item, tags it `agent:needs-info`, releases the claim and fails
the run. Nothing is retried automatically.

## What stops runaway behaviour

- `DRY_RUN`, `MAX_CONCURRENT`, `GROOM_MAX_SPEC_QUEUE`
- Turn and time limits per role
- Path guard on the real diff, not on what the agent says it did
- Branch policies on the default branch (you set them): required reviewers, build validation
- No agent role can merge; the review role cannot even write files

## Expert subagents

The implement and review roles may use expert subagents (tool `Agent`; `Task` is accepted too). Put one
Markdown file per expert in `.claude/agents/` of your code repository, for example a Go, infrastructure or
security expert. The implementer hands each part of the work to the expert for its area; the reviewer asks each
expert to review its part. Each expert is a Microsoft Agent Framework agent of its own, offered to the run as a
tool. It gets the run's tools cut down to the `tools:` list in its front matter, never more, and cannot call other
experts. Agents cannot change
`.claude/`: only a reviewed human pull request can. More experts cost more tokens per run.

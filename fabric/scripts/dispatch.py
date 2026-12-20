#!/usr/bin/env python3
"""Dispatcher: look at Azure Boards, claim ready work, and queue one agent run per item.

State -> role:  Spec needed -> spec,  Ready to build -> implement,  PR review -> review.
Also releases claims that went stale (an agent run that died without cleaning up).
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado as adomod, config, log  # noqa: E402

ROLE_BY_STATE = [("spec_needed", "spec"), ("ready", "implement"), ("pr_review", "review")]
# Every state in which an item can hold a claim, so a spec or review run counts against MAX_CONCURRENT too.
CLAIM_STATES = ("spec_needed", "ready", "in_progress", "pr_review")


def base_clauses(cfg):
    types = ", ".join(f"'{adomod.q(t)}'" for t in cfg.work_item_types)
    c = [f"[System.TeamProject] = '{adomod.q(cfg.project)}'", f"[System.WorkItemType] IN ({types})"]
    if cfg.area_path:
        c.append(f"[System.AreaPath] UNDER '{adomod.q(cfg.area_path)}'")
    for t in cfg.scope_tags:
        c.append(f"[System.Tags] CONTAINS '{adomod.q(t)}'")
    return c


def wiql(cfg, state_key, with_claim=False, without_claim=False):
    c = base_clauses(cfg) + [f"[System.State] = '{adomod.q(cfg.states[state_key])}'"]
    if without_claim:
        c.append(f"[System.Tags] NOT CONTAINS '{adomod.q(cfg.tag_claimed)}'")
    if with_claim:
        c.append(f"[System.Tags] CONTAINS '{adomod.q(cfg.tag_claimed)}'")
    if state_key == "pr_review":
        c.append(f"[System.Tags] NOT CONTAINS '{adomod.q(cfg.tag_reviewed)}'")
    return ("SELECT [System.Id] FROM WorkItems WHERE " + " AND ".join(c) +
            " ORDER BY [Microsoft.VSTS.Common.Priority] ASC, [Microsoft.VSTS.Common.StackRank] ASC, [System.Id] ASC")


def parse_date(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def claimed_ids(cfg, ado):
    ids = []
    for key in CLAIM_STATES:
        ids += ado.wiql(wiql(cfg, key, with_claim=True), top=50)
    return ids


def release_stale(cfg, ado):
    ids = claimed_ids(cfg, ado)
    now = datetime.now(timezone.utc)
    for it in ado.items(ids):
        changed = parse_date(adomod.field(it, "System.ChangedDate"))
        if changed and (now - changed).total_seconds() > cfg.claim_ttl_minutes * 60:
            log.warn(f"releasing stale claim on #{it['id']}")
            ado.release(it["id"], cfg.tag_claimed)
            ado.comment(it["id"], f"AI fabric: released a claim that had been idle for over {cfg.claim_ttl_minutes} minutes.")


def main():
    cfg = config.load()
    ado = adomod.Ado(cfg.org_url, cfg.project, cfg.token, cfg.pat, cfg.dry_run)
    release_stale(cfg, ado)

    running = len(claimed_ids(cfg, ado))
    slots = max(0, cfg.max_concurrent - running)
    log.section(f"running={running} max={cfg.max_concurrent} free slots={slots}")
    queued, rows = 0, []
    # Review work first (it unblocks humans), then implementation, then specs.
    for state_key, role in [("pr_review", "review"), ("ready", "implement"), ("spec_needed", "spec")]:
        if queued >= slots:
            break
        ids = ado.wiql(wiql(cfg, state_key, without_claim=True), top=20)
        for it in ado.items(ids):
            if queued >= slots:
                break
            wid = it["id"]
            if not ado.claim(wid, cfg.tag_claimed):
                log.info(f"#{wid}: already claimed, skipping")
                continue
            try:
                run = ado.queue_pipeline(cfg.agent_pipeline, {"role": role, "workItemId": wid})
            except Exception as e:  # keep the queue honest: a claim without a run would block the item
                ado.release(wid, cfg.tag_claimed)
                log.error(f"#{wid}: could not queue pipeline '{cfg.agent_pipeline}': {e}")
                continue
            log.info(f"#{wid} -> {role}: run {run.get('id')} {run.get('url', '')}")
            rows.append(f"| [#{wid}]({ado.item_url(wid)}) | {role} | [{run.get('id')}]({run.get('url', '')}) |")
            queued += 1
    log.info(f"queued {queued} run(s)")
    if rows:
        log.summary(cfg.artifact_dir, "dispatch", [f"Queued {queued} agent run(s).", "", "| Item | Role | Run |", "|---|---|---|"] + rows)


if __name__ == "__main__":
    main()

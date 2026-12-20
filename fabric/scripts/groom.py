#!/usr/bin/env python3
"""Backlog grooming ("task cleaning").

Looks at items in the Backlog state, asks the model to judge each one (ready, needs info, too big,
duplicate) and posts the finding as a comment plus a tag. It can optionally promote a few ready items to
"Spec needed" (cap: GROOM_MAX_SPEC_QUEUE) and optionally create child tasks for items that are too big.
It never changes an item's state beyond Backlog -> Spec needed and never deletes anything.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado as adomod, agent, config, log, prompts, textutil  # noqa: E402

VERDICTS = {"ready", "needs_info", "too_big", "duplicate", "stale"}


def backlog_ids(cfg, ado):
    c = [f"[System.TeamProject] = '{adomod.q(cfg.project)}'",
         "[System.WorkItemType] IN (" + ", ".join(f"'{adomod.q(t)}'" for t in cfg.work_item_types) + ")",
         f"[System.State] = '{adomod.q(cfg.states['backlog'])}'",
         f"[System.Tags] NOT CONTAINS '{adomod.q(cfg.tag_groomed)}'"]
    if cfg.area_path:
        c.append(f"[System.AreaPath] UNDER '{adomod.q(cfg.area_path)}'")
    q = ("SELECT [System.Id] FROM WorkItems WHERE " + " AND ".join(c) +
         " ORDER BY [Microsoft.VSTS.Common.Priority] ASC, [Microsoft.VSTS.Common.StackRank] ASC, [System.Id] ASC")
    return ado.wiql(q, top=cfg.groom_max_items)


def spec_queue_size(cfg, ado):
    c = [f"[System.TeamProject] = '{adomod.q(cfg.project)}'",
         f"[System.State] IN ('{adomod.q(cfg.states['spec_needed'])}', '{adomod.q(cfg.states['spec_review'])}')"]
    return len(ado.wiql("SELECT [System.Id] FROM WorkItems WHERE " + " AND ".join(c), top=200))


def judge(cfg, items, titles_context):
    views = [prompts.work_item_view(i) for i in items]
    instructions, task = prompts.parts(cfg, "groom", items=views, other_open_titles=titles_context)
    res = agent.run(cfg, "groom", instructions, task, cfg.repo_dir, prompts.load_tools(cfg, "groom"))
    if not res.ok:
        raise RuntimeError(res.reason)
    data = textutil.extract_json(res.text)
    return {int(r["id"]): r for r in data.get("items", []) if "id" in r}


def main():
    cfg = config.load()
    ado = adomod.Ado(cfg.org_url, cfg.project, cfg.token, cfg.pat, cfg.dry_run)
    ids = backlog_ids(cfg, ado)
    if not ids:
        log.info("nothing to groom")
        return
    items = ado.items(ids)
    log.section(f"grooming {len(items)} item(s)")
    context = [adomod.field(i, "System.Title") for i in items]
    verdicts = judge(cfg, items, context)

    room = max(0, cfg.groom_max_spec_queue - spec_queue_size(cfg, ado)) if cfg.groom_auto_promote else 0
    summary = []
    for it in items:
        wid = it["id"]
        v = verdicts.get(wid)
        if not v or v.get("verdict") not in VERDICTS:
            log.warn(f"#{wid}: no usable verdict, leaving it for the next run")
            continue
        verdict, why = v["verdict"], str(v.get("reason", "")).strip()
        lines = [f"AI fabric backlog review: {verdict.replace('_', ' ')}.", why]
        if v.get("suggested_acceptance_criteria"):
            lines.append("Suggested acceptance criteria:\n" + "\n".join(f"- {x}" for x in v["suggested_acceptance_criteria"]))
        if v.get("questions"):
            lines.append("Questions for the author:\n" + "\n".join(f"- {x}" for x in v["questions"]))
        if v.get("split"):
            lines.append("Suggested split:\n" + "\n".join(f"- {x.get('title', '')}" for x in v["split"]))
        if v.get("duplicate_of"):
            lines.append(f"Possible duplicate of #{v['duplicate_of']}")
        ado.comment(wid, "\n\n".join(l for l in lines if l))

        add = [cfg.tag_groomed]
        if verdict == "needs_info":
            add.append(cfg.tag_needs_info)
        if verdict == "too_big":
            add.append(cfg.tag_too_big)
        ado.update_tags(wid, add=add)

        if cfg.groom_set_priority and v.get("priority") in (1, 2, 3, 4):
            ado.patch(wid, [{"op": "add", "path": "/fields/Microsoft.VSTS.Common.Priority", "value": v["priority"]}])
        if verdict == "too_big" and cfg.groom_create_children:
            for part in (v.get("split") or [])[:6]:
                ado.create_child(it, cfg.child_type, part.get("title", "Part"), part.get("description", ""), [cfg.tag_groomed])
        if verdict == "ready" and room > 0:
            ado.set_state(wid, cfg.states["spec_needed"])
            room -= 1
            verdict = "ready -> promoted"
        summary.append({"id": wid, "title": adomod.field(it, "System.Title"), "verdict": verdict})

    log.section("summary")
    for s in summary:
        log.info(f"#{s['id']} {s['verdict']}: {s['title']}")
    if cfg.artifact_dir:
        with open(os.path.join(cfg.artifact_dir, "groom-summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
    log.summary(cfg.artifact_dir, "groom", [f"Groomed {len(summary)} item(s).", "", "| Item | Verdict | Title |", "|---|---|---|"]
                + [f"| [#{s['id']}]({ado.item_url(s['id'])}) | {s['verdict']} | {log.cell(s['title'])} |" for s in summary])


if __name__ == "__main__":
    main()

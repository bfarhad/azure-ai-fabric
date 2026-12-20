#!/usr/bin/env python3
"""Run one agent role on one work item: spec, implement or review.

Usage: run_agent.py --role spec|implement|review --work-item 123

The agent edits files in a checkout and never sees git or Boards credentials. This runner checks the
real diff against the role's allowed paths, then commits, pushes, opens the pull request and moves the
Boards item. On any failure it comments, tags the item Blocked and releases the claim.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado as adomod, agent, config, gitutil, guard, log, prompts, scm, textutil  # noqa: E402

SPEC_ALLOW = ["openspec/**"]


def change_id(wid):
    return f"wi-{wid}"


def branch_for(role, wid, title):
    prefix = "ai-spec" if role == "spec" else "ai"
    return f"{prefix}/{wid}-{textutil.slug(title)}"


def pr_body(cfg, wid, role, summary, res):
    return (f"AB#{wid}\n\n{summary}\n\n---\n"
            f"Opened by the AI fabric ({role} role). A human must review and merge this pull request.\n"
            f"Model tokens for this run: {res.input_tokens} in, {res.output_tokens} out; {res.tool_calls} tool calls")


def prepare_branch(cfg, scm_, branch, role):
    env = scm_.git_env()
    gitutil.fetch(cfg.repo_dir, env=env)
    base = f"origin/{cfg.default_branch}"
    if role == "implement" and gitutil.remote_branch_exists(cfg.repo_dir, branch, env=env):
        gitutil.checkout_branch(cfg.repo_dir, branch, f"origin/{branch}")  # continue earlier work (review feedback)
    else:
        gitutil.checkout_branch(cfg.repo_dir, branch, base)


def run_edit_role(cfg, ado, scm_, role, item):
    wid = item["id"]
    title = adomod.field(item, "System.Title")
    branch = branch_for(role, wid, title)
    prepare_branch(cfg, scm_, branch, role)
    existing_pr = scm_.find_pr(wid) if role == "implement" else None
    feedback = scm_.pr_comments(existing_pr) if existing_pr else []
    ctx = {"work_item": prompts.work_item_view(item), "change_id": change_id(wid), "branch": branch,
           "reviewer_feedback": feedback}
    if cfg.repo_dir and os.path.exists(os.path.join(cfg.repo_dir, "openspec", "changes", change_id(wid))):
        ctx["spec_exists"] = True
    allow = SPEC_ALLOW if role == "spec" else None
    git_before = gitutil.git_dir_digest(cfg.repo_dir)
    res = agent.run(cfg, role, *prompts.parts(cfg, role, **ctx), cfg.repo_dir, prompts.load_tools(cfg, role), allow=allow)
    if gitutil.git_dir_digest(cfg.repo_dir) != git_before:
        raise RuntimeError("the git configuration or hooks changed during the agent run; nothing is pushed")
    if not res.ok:
        raise RuntimeError(res.reason)

    changed = gitutil.changed_files(cfg.repo_dir)
    if not changed:
        raise RuntimeError("the agent finished without changing any files. Its last answer:\n\n"
                           + (textutil.truncate(res.text, 2500) or "(empty)"))
    deny = guard.DEFAULT_DENY + cfg.guard_deny
    problems = guard.check(changed, allow=allow, deny=deny)
    if problems:
        gitutil.discard_changes(cfg.repo_dir)
        raise RuntimeError("change rejected by the path guard:\n" + "\n".join(problems))
    msg = f"{'spec' if role == 'spec' else 'feat'}: {title} (AB#{wid})"
    if not gitutil.commit_all(cfg.repo_dir, msg):
        raise RuntimeError("nothing to commit")
    if cfg.dry_run:
        log.info(f"[dry-run] would push {branch}")
    else:
        scm_.push(cfg.repo_dir, branch)
    summary = textutil.truncate(res.text, 3500)
    pr = existing_pr or scm_.create_pr(branch, cfg.default_branch, f"{msg}", pr_body(cfg, wid, role, summary, res), wid)
    if existing_pr:
        scm_.comment_pr(existing_pr, f"The implementer pushed updates.\n\n{summary}")
    target = cfg.states["spec_review"] if role == "spec" else cfg.states["pr_review"]
    ado.set_state(wid, target)
    ado.update_tags(wid, remove=[cfg.tag_claimed, cfg.tag_reviewed])
    ado.comment(wid, f"AI fabric ({role}) opened a pull request: {pr.get('url', '')}\n\n{textutil.truncate(summary, 1500)}")
    log.info(f"done: {pr.get('url', '')}")
    return pr.get("url", "")


def run_review(cfg, ado, scm_, item):
    wid = item["id"]
    pr = scm_.find_pr(wid)
    if not pr:
        done = scm_.find_pr(wid, merged=True)
        if not done:
            raise RuntimeError(f"no open pull request mentions AB#{wid}")
        # A person merged it before the review ran: the review is moot, the item is done.
        ado.set_state(wid, cfg.states["merged"])
        ado.update_tags(wid, remove=[cfg.tag_claimed])
        ado.comment(wid, f"AI fabric: the pull request was merged before the review ran: {done.get('url', '')}")
        log.info(f"already merged: {done.get('url', '')}")
        return done.get("url", "")
    env = scm_.git_env()
    gitutil.fetch(cfg.repo_dir, env=env)
    base, head = f"origin/{cfg.default_branch}", f"origin/{pr['source']}"
    gitutil.checkout_branch(cfg.repo_dir, f"review-{wid}", head)
    diff = gitutil.git(["diff", f"{base}...{head}"], cfg.repo_dir)
    ctx = {"work_item": prompts.work_item_view(item), "change_id": change_id(wid),
           "diff": textutil.truncate(diff, 120000), "pull_request": {"id": pr["id"], "title": pr["title"]}}
    git_before = gitutil.git_dir_digest(cfg.repo_dir)
    res = agent.run(cfg, "review", *prompts.parts(cfg, "review", **ctx), cfg.repo_dir, prompts.load_tools(cfg, "review"))
    if gitutil.git_dir_digest(cfg.repo_dir) != git_before:
        raise RuntimeError("the git configuration or hooks changed during the review run")
    if not res.ok:
        raise RuntimeError(res.reason)
    if gitutil.changed_files(cfg.repo_dir):
        gitutil.discard_changes(cfg.repo_dir)
        log.warn("the reviewer changed files; changes discarded")
    scm_.comment_pr(pr, "AI review (advisory only; a human decides):\n\n" + textutil.truncate(res.text, 20000))
    ado.update_tags(wid, add=[cfg.tag_reviewed], remove=[cfg.tag_claimed])
    ado.comment(wid, f"AI fabric review posted on the pull request: {pr.get('url', '')}")
    return pr.get("url", "")


def fail(cfg, ado, wid, reason):
    log.error(reason)
    try:
        ado.comment(wid, f"AI fabric could not finish this item.\n\n{textutil.truncate(reason, 3000)}\n\n"
                         f"The item is tagged '{cfg.tag_needs_info}'. Fix the cause, remove the tag, and it will be picked up again.")
        ado.update_tags(wid, add=[cfg.tag_needs_info], remove=[cfg.tag_claimed])
    except Exception as e:  # never mask the original failure
        log.warn(f"could not report failure to Boards: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=["spec", "implement", "review"])
    ap.add_argument("--work-item", required=True, type=int)
    a = ap.parse_args()
    cfg = config.load()
    ado = adomod.Ado(cfg.org_url, cfg.project, cfg.token, cfg.pat, cfg.dry_run)
    wid = a.work_item
    try:
        item = ado.item(wid)
        if a.role == "implement":
            ado.set_state(wid, cfg.states["in_progress"])
        scm_ = scm.get_scm(cfg, ado)
        if a.role == "review":
            url = run_review(cfg, ado, scm_, item)
        else:
            url = run_edit_role(cfg, ado, scm_, a.role, item)
    except Exception as e:
        fail(cfg, ado, wid, str(e))
        report(cfg, ado, a.role, wid, "Failed:\n\n```\n" + textutil.truncate(str(e), 3000).replace("```", "'''") + "\n```")
        sys.exit(1)
    report(cfg, ado, a.role, wid, f"Pull request: {url}")


def report(cfg, ado, role, wid, result):
    log.summary(cfg.artifact_dir, "agent", [f"{role} for [#{wid}]({ado.item_url(wid)})", "", result])


if __name__ == "__main__":
    main()

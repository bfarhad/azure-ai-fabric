"""Source control providers: Azure Repos Git and GitHub behind one interface.

The provider is detected from the pipeline (BUILD_REPOSITORY_PROVIDER) or forced with REPO_PROVIDER.
A pull request is linked to its work item by "AB#<id>" in the title and body (GitHub) and by
workItemRefs (Azure Repos).
"""
import re
import urllib.parse

from . import gitutil, http, log, textutil


def _pr_matches(wid, *texts):
    pat = re.compile(rf"AB#{wid}(?!\d)")
    return any(pat.search(t or "") for t in texts)


class Scm:
    name = ""

    def git_env(self):
        raise NotImplementedError

    def create_pr(self, branch, base, title, body, wid):
        raise NotImplementedError

    def find_pr(self, wid, merged=False):
        """The newest open pull request for the work item, or with merged=True the newest merged one."""
        raise NotImplementedError

    def pr_comments(self, pr, limit=20):
        raise NotImplementedError

    def comment_pr(self, pr, text):
        raise NotImplementedError

    def push(self, repo_dir, branch):
        gitutil.push(repo_dir, branch, env=self.git_env())


class AzureRepos(Scm):
    name = "azuredevops"

    def __init__(self, cfg, ado):
        self.cfg, self.ado = cfg, ado

    def git_env(self):
        if self.cfg.pat:
            return gitutil.auth_env("basic", ":" + self.cfg.pat)
        return gitutil.auth_env("bearer", self.cfg.token)

    def _repo(self):
        return self.cfg.repo_id or urllib.parse.quote(self.cfg.repo_name)

    def _base(self):
        return f"{self.ado.proj_url()}/_apis/git/repositories/{self._repo()}"

    def _pr(self, r):
        pid = r["pullRequestId"]
        return {
            "id": pid,
            "source": r["sourceRefName"][len("refs/heads/"):] if r["sourceRefName"].startswith("refs/heads/") else r["sourceRefName"],
            "title": r.get("title", ""),
            "url": f"{self.ado.proj_url()}/_git/{urllib.parse.quote(self.cfg.repo_name)}/pullrequest/{pid}",
        }

    def create_pr(self, branch, base, title, body, wid):
        if self.ado.dry_run:
            log.info(f"[dry-run] create PR {branch} -> {base}: {title}")
            return {"id": 0, "source": branch, "title": title, "url": "(dry run)"}
        r = http.request("POST", f"{self._base()}/pullrequests?api-version=7.1", self.ado.headers(), {
            "sourceRefName": f"refs/heads/{branch}",
            "targetRefName": f"refs/heads/{base}",
            "title": title,
            "description": body[:3900],
            "workItemRefs": [{"id": str(wid)}],
            "labels": [{"name": textutil.AI_LABEL}],
        })
        return self._pr(r)

    def find_pr(self, wid, merged=False):
        status = "completed" if merged else "active"
        r = http.request("GET", f"{self._base()}/pullrequests?searchCriteria.status={status}&$top=100&api-version=7.1",
                         self.ado.headers()) or {}
        hits = [p for p in r.get("value", []) if _pr_matches(wid, p.get("title"), p.get("description"))]
        if not hits:
            return None
        hits.sort(key=lambda p: p.get("creationDate", ""), reverse=True)
        return self._pr(hits[0])

    def pr_comments(self, pr, limit=20):
        r = http.request("GET", f"{self._base()}/pullrequests/{pr['id']}/threads?api-version=7.1", self.ado.headers()) or {}
        out = []
        for th in r.get("value", []):
            for c in th.get("comments", []):
                if c.get("commentType") != "system" and c.get("content"):
                    out.append(c["content"])
        return out[-limit:]

    def comment_pr(self, pr, text):
        if self.ado.dry_run:
            log.info(f"[dry-run] comment on PR {pr.get('id')}")
            return
        http.request("POST", f"{self._base()}/pullrequests/{pr['id']}/threads?api-version=7.1", self.ado.headers(),
                     {"comments": [{"parentCommentId": 0, "content": textutil.marked(text)[:150000], "commentType": 1}], "status": 1})


class GitHub(Scm):
    name = "github"

    def __init__(self, cfg, dry_run=False):
        self.cfg, self.dry_run = cfg, dry_run

    def git_env(self):
        return gitutil.auth_env("basic", "x-access-token:" + self.cfg.github_token)

    def _h(self):
        return {"Authorization": "Bearer " + self.cfg.github_token, "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}

    def _repo(self):
        return self.cfg.repo_name  # "owner/repo"

    def _pr(self, r):
        return {"id": r["number"], "source": r["head"]["ref"], "title": r.get("title", ""), "url": r.get("html_url", "")}

    def create_pr(self, branch, base, title, body, wid):
        if self.dry_run:
            log.info(f"[dry-run] create PR {branch} -> {base}: {title}")
            return {"id": 0, "source": branch, "title": title, "url": "(dry run)"}
        r = http.request("POST", f"{self.cfg.github_api}/repos/{self._repo()}/pulls", self._h(),
                         {"title": title, "head": branch, "base": base, "body": body[:60000]})
        try:  # the pull request exists already: a missing label must not fail the run
            http.request("POST", f"{self.cfg.github_api}/repos/{self._repo()}/issues/{r['number']}/labels", self._h(),
                         {"labels": [textutil.AI_LABEL]})
        except http.HttpError as e:
            log.warn(f"could not label PR {r['number']} {textutil.AI_LABEL}: {e}")
        return self._pr(r)

    def find_pr(self, wid, merged=False):
        state = "closed" if merged else "open"
        r = http.request("GET", f"{self.cfg.github_api}/repos/{self._repo()}/pulls?state={state}&per_page=100",
                         self._h()) or []
        hits = [p for p in r if _pr_matches(wid, p.get("title"), p.get("body")) and (not merged or p.get("merged_at"))]
        if not hits:
            return None
        hits.sort(key=lambda p: p.get("created_at", ""), reverse=True)
        return self._pr(hits[0])

    def pr_comments(self, pr, limit=20):
        r = http.request("GET", f"{self.cfg.github_api}/repos/{self._repo()}/issues/{pr['id']}/comments?per_page=100",
                         self._h()) or []
        return [c["body"] for c in r if c.get("body")][-limit:]

    def comment_pr(self, pr, text):
        if self.dry_run:
            log.info(f"[dry-run] comment on PR {pr.get('id')}")
            return
        http.request("POST", f"{self.cfg.github_api}/repos/{self._repo()}/issues/{pr['id']}/comments", self._h(),
                     {"body": textutil.marked(text)[:60000]})


def get_scm(cfg, ado):
    if cfg.provider == "github":
        if not cfg.github_token:
            raise RuntimeError("GITHUB_TOKEN is not set: add it to the variable group as a secret")
        return GitHub(cfg, dry_run=cfg.dry_run)
    return AzureRepos(cfg, ado)

"""Azure DevOps REST: Boards work items, comments, and queueing pipeline runs."""
import base64
import urllib.parse

from . import http, log, textutil

API = "7.1"


class Ado:
    def __init__(self, org_url, project, token="", pat="", dry_run=False):
        self.org = org_url.rstrip("/")
        self.project = project
        self.dry_run = dry_run
        if pat:
            self.auth = "Basic " + base64.b64encode((":" + pat).encode()).decode()
        else:
            self.auth = "Bearer " + token

    # --- plumbing -------------------------------------------------------------------------
    def headers(self, content_type=None):
        h = {"Authorization": self.auth, "Accept": "application/json"}
        if content_type:
            h["Content-Type"] = content_type
        return h

    def proj_url(self):
        return f"{self.org}/{urllib.parse.quote(self.project)}"

    def item_url(self, wid):
        return f"{self.proj_url()}/_workitems/edit/{wid}"

    def _write_guard(self, what):
        if self.dry_run:
            log.info(f"[dry-run] {what}")
            return True
        return False

    # --- reads ----------------------------------------------------------------------------
    def wiql(self, query, top=200):
        r = http.request("POST", f"{self.proj_url()}/_apis/wit/wiql?api-version={API}&$top={top}",
                         self.headers(), {"query": query})
        return [w["id"] for w in (r or {}).get("workItems", [])]

    def items(self, ids):
        out = []
        for i in range(0, len(ids), 200):
            r = http.request("POST", f"{self.org}/_apis/wit/workitemsbatch?api-version={API}",
                             self.headers(), {"ids": ids[i:i + 200]})
            out.extend((r or {}).get("value", []))
        order = {w: n for n, w in enumerate(ids)}
        out.sort(key=lambda w: order.get(w["id"], 0))
        return out

    def item(self, wid):
        return http.request("GET", f"{self.org}/_apis/wit/workitems/{wid}?api-version={API}", self.headers())

    # --- writes ---------------------------------------------------------------------------
    def patch(self, wid, ops):
        if self._write_guard(f"PATCH work item {wid}: {ops}"):
            return None
        return http.request("PATCH", f"{self.org}/_apis/wit/workitems/{wid}?api-version={API}",
                            self.headers("application/json-patch+json"), ops)

    def comment(self, wid, text):
        if self._write_guard(f"comment on work item {wid}: {textutil.truncate(text, 200)}"):
            return None
        return http.request("POST",
                            f"{self.proj_url()}/_apis/wit/workItems/{wid}/comments?api-version=7.1-preview.4",
                            self.headers(), {"text": textutil.to_html(textutil.marked(textutil.truncate(text, 30000)))})

    def set_state(self, wid, state):
        return self.patch(wid, [{"op": "add", "path": "/fields/System.State", "value": state}])

    def update_tags(self, wid, add=(), remove=()):
        it = self.item(wid)
        tags = textutil.parse_tags(it["fields"].get("System.Tags", ""))
        new = [t for t in tags if t.lower() not in {r.lower() for r in remove}]
        for t in add:
            if t.lower() not in {x.lower() for x in new}:
                new.append(t)
        if new == tags:
            return False
        # Boards ignores "add" with fewer tags (it only merges), so removing a tag needs "replace".
        op = "replace" if tags else "add"
        self.patch(wid, [{"op": op, "path": "/fields/System.Tags", "value": textutil.join_tags(new)}])
        return True

    def claim(self, wid, tag):
        """Add `tag` only if nobody else did first. Uses the work item revision as an optimistic lock."""
        it = self.item(wid)
        tags = textutil.parse_tags(it["fields"].get("System.Tags", ""))
        if tag.lower() in {t.lower() for t in tags}:
            return False
        tags.append(tag)
        ops = [{"op": "test", "path": "/rev", "value": it["rev"]},
               {"op": "add", "path": "/fields/System.Tags", "value": textutil.join_tags(tags)}]
        if self.dry_run:
            log.info(f"[dry-run] claim work item {wid} with tag {tag}")
            return True
        try:
            self.patch(wid, ops)
        except http.HttpError as e:
            if e.status in (400, 409, 412):  # revision moved: someone else changed the item
                again = self.item(wid)
                now = textutil.parse_tags(again["fields"].get("System.Tags", ""))
                if tag.lower() in {t.lower() for t in now}:
                    return False
            raise
        return True

    def release(self, wid, *tags):
        return self.update_tags(wid, remove=tags)

    def create_child(self, parent, work_type, title, description="", tags=()):
        pf = parent["fields"]
        ops = [
            {"op": "add", "path": "/fields/System.Title", "value": title[:250]},
            {"op": "add", "path": "/fields/System.Description", "value": textutil.to_html(description)},
            {"op": "add", "path": "/fields/System.AreaPath", "value": pf.get("System.AreaPath", self.project)},
            {"op": "add", "path": "/fields/System.IterationPath", "value": pf.get("System.IterationPath", self.project)},
            {"op": "add", "path": "/relations/-",
             "value": {"rel": "System.LinkTypes.Hierarchy-Reverse",
                       "url": f"{self.org}/_apis/wit/workItems/{parent['id']}"}},
        ]
        if tags:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": textutil.join_tags(list(tags))})
        if self._write_guard(f"create child {work_type} '{title}' under {parent['id']}"):
            return None
        t = urllib.parse.quote("$" + work_type)
        return http.request("POST", f"{self.proj_url()}/_apis/wit/workitems/{t}?api-version={API}",
                            self.headers("application/json-patch+json"), ops)

    # --- pipelines ------------------------------------------------------------------------
    def pipeline_id(self, name):
        r = http.request("GET", f"{self.proj_url()}/_apis/pipelines?api-version={API}&$top=500", self.headers())
        for p in (r or {}).get("value", []):
            if p.get("name") == name:
                return p["id"]
        raise KeyError(f"pipeline '{name}' not found in project '{self.project}'")

    def queue_pipeline(self, name, template_parameters):
        if self._write_guard(f"queue pipeline {name} with {template_parameters}"):
            return {"id": 0, "url": ""}
        pid = self.pipeline_id(name)
        body = {"templateParameters": {k: str(v) for k, v in template_parameters.items()}}
        r = http.request("POST", f"{self.proj_url()}/_apis/pipelines/{pid}/runs?api-version={API}",
                         self.headers(), body) or {}
        return {"id": r.get("id"), "url": r.get("_links", {}).get("web", {}).get("href", "")}


def field(item, name, default=""):
    return item.get("fields", {}).get(name, default)


def tags_of(item):
    return textutil.parse_tags(field(item, "System.Tags", ""))


def priority_of(item, default=3):
    try:
        return int(field(item, "Microsoft.VSTS.Common.Priority", default))
    except (TypeError, ValueError):
        return default


def q(s):
    """Escape a value for a WIQL string literal."""
    return str(s).replace("'", "''")

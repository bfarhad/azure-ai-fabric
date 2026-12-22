"""aif/http.py against a local HTTP server; aif/ado.py and aif/scm.py with http.request mocked."""
import base64
import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado, config, http, scm  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    """Answers from the server's `script`: a list of (status, body) pairs, one per request."""

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.server.seen.append((self.command, self.path, dict(self.headers), self.rfile.read(n)))
        status, body = self.server.script.pop(0)
        if status is None:  # drop the connection without a reply
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST

    def log_message(self, *a):
        pass


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.seen = []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/x"
        sleep = mock.patch.object(http.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def test_json_body_and_reply(self):
        self.srv.script = [(200, b'{"ok": true}')]
        self.assertEqual(http.request("POST", self.url, {"Authorization": "Bearer t"}, {"a": 1}), {"ok": True})
        method, _, headers, body = self.srv.seen[0]
        self.assertEqual((method, json.loads(body)), ("POST", {"a": 1}))
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["Authorization"], "Bearer t")

    def test_empty_reply_is_none(self):
        self.srv.script = [(204, b"")]
        self.assertIsNone(http.request("GET", self.url))

    def test_throttling_and_5xx_are_retried(self):
        self.srv.script = [(429, b"slow down"), (503, b"busy"), (200, b"[1]")]
        self.assertEqual(http.request("GET", self.url), [1])
        self.assertEqual(len(self.srv.seen), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [1, 2])

    def test_client_error_is_not_retried(self):
        self.srv.script = [(404, b"no such item")]
        with self.assertRaises(http.HttpError) as e:
            http.request("GET", self.url)
        self.assertEqual((e.exception.status, e.exception.body), (404, "no such item"))
        self.assertEqual(len(self.srv.seen), 1)

    def test_retries_run_out(self):
        self.srv.script = [(502, b"bad gateway")] * 3
        with self.assertRaises(http.HttpError) as e:
            http.request("GET", self.url, retries=2)
        self.assertEqual(e.exception.status, 502)

    def test_dropped_connection_is_retried(self):
        self.srv.script = [(None, b""), (200, b"[1]")]
        self.assertEqual(http.request("GET", self.url), [1])

    def test_unreachable_host_is_status_0(self):
        with socket.socket() as s:  # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with self.assertRaises(http.HttpError) as e:
            http.request("GET", f"http://127.0.0.1:{port}/x", retries=1, timeout=2)
        self.assertEqual(e.exception.status, 0)


class AdoClientTests(unittest.TestCase):
    def setUp(self):
        self.a = ado.Ado("https://dev.azure.com/o/", "My Proj", token="t")

    def test_pat_is_basic_auth(self):
        a = ado.Ado("https://dev.azure.com/o", "P", pat="secret")
        self.assertEqual(a.headers()["Authorization"], "Basic " + base64.b64encode(b":secret").decode())
        self.assertEqual(self.a.headers("application/json-patch+json")["Content-Type"], "application/json-patch+json")

    def test_wiql_returns_ids(self):
        with mock.patch.object(http, "request", return_value={"workItems": [{"id": 3}, {"id": 1}]}) as r:
            self.assertEqual(self.a.wiql("SELECT", top=5), [3, 1])
        self.assertIn("/My%20Proj/_apis/wit/wiql?", r.call_args.args[1])
        self.assertIn("$top=5", r.call_args.args[1])

    def test_items_are_batched_and_keep_the_order(self):
        ids = list(range(450, 0, -1))
        with mock.patch.object(http, "request", side_effect=lambda m, u, h, b: {"value": [{"id": i} for i in b["ids"][::-1]]}) as r:
            self.assertEqual([w["id"] for w in self.a.items(ids)], ids)
        self.assertEqual([len(c.args[3]["ids"]) for c in r.call_args_list], [200, 200, 50])

    def test_create_child_links_the_parent(self):
        parent = {"id": 9, "fields": {"System.AreaPath": "P\\Team"}}
        with mock.patch.object(http, "request") as r:
            self.a.create_child(parent, "User Story", "x" * 300, "<b>", ["agent:groomed"])
        url, ops = r.call_args.args[1], r.call_args.args[3]
        self.assertIn("/_apis/wit/workitems/%24User%20Story?", url)
        self.assertEqual(len(ops[0]["value"]), 250)
        self.assertEqual(ops[2]["value"], "P\\Team")
        self.assertEqual(ops[3]["value"], "My Proj")  # no iteration on the parent: the project root
        self.assertEqual(ops[4]["value"]["url"], "https://dev.azure.com/o/_apis/wit/workItems/9")
        self.assertEqual(ops[5]["value"], "agent:groomed")

    def test_queue_pipeline_by_name(self):
        pipes = {"value": [{"name": "other", "id": 1}, {"name": "ai-fabric-agent", "id": 4}]}
        run = {"id": 77, "_links": {"web": {"href": "https://example.invalid/run/77"}}}
        with mock.patch.object(http, "request", side_effect=[pipes, run]) as r:
            self.assertEqual(self.a.queue_pipeline("ai-fabric-agent", {"workItem": 5}),
                             {"id": 77, "url": "https://example.invalid/run/77"})
        self.assertIn("/_apis/pipelines/4/runs?", r.call_args.args[1])
        self.assertEqual(r.call_args.args[3], {"templateParameters": {"workItem": "5"}})

    def test_unknown_pipeline_raises(self):
        with mock.patch.object(http, "request", return_value={"value": []}):
            with self.assertRaisesRegex(KeyError, "not found"):
                self.a.pipeline_id("ai-fabric-agent")

    def test_claim_conflict_without_our_tag_reraises(self):
        item = {"id": 5, "rev": 7, "fields": {}}
        with mock.patch.object(self.a, "item", return_value=item), \
                mock.patch.object(self.a, "patch", side_effect=http.HttpError(409, "rev", "u")):
            with self.assertRaises(http.HttpError):
                self.a.claim(5, "agent:claimed")

    def test_update_tags_without_change_writes_nothing(self):
        item = {"id": 5, "fields": {"System.Tags": "Go"}}
        with mock.patch.object(self.a, "item", return_value=item), mock.patch.object(self.a, "patch") as p:
            self.assertFalse(self.a.update_tags(5, add=["go"], remove=["absent"]))
            p.assert_not_called()

    def test_field_helpers(self):
        it = {"fields": {"System.Tags": "a; b", "Microsoft.VSTS.Common.Priority": "x"}}
        self.assertEqual(ado.tags_of(it), ["a", "b"])
        self.assertEqual(ado.priority_of(it), 3)
        self.assertEqual(ado.priority_of({"fields": {"Microsoft.VSTS.Common.Priority": 1}}), 1)


class AzureReposTests(unittest.TestCase):
    def setUp(self):
        self.ado = ado.Ado("https://dev.azure.com/o", "P", token="t")
        self.r = scm.AzureRepos(config.Config(repo_name="my repo", token="t"), self.ado)

    def test_git_env_uses_the_token_or_the_pat(self):
        self.assertIn("bearer t", self.r.git_env()["GIT_CONFIG_VALUE_0"])
        pat = scm.AzureRepos(config.Config(pat="p"), self.ado).git_env()["GIT_CONFIG_VALUE_0"]
        self.assertIn("basic " + base64.b64encode(b":p").decode(), pat)

    def test_find_pr_takes_the_newest_exact_match(self):
        prs = {"value": [
            {"pullRequestId": 1, "title": "AB#12 other item", "sourceRefName": "refs/heads/a", "creationDate": "3"},
            {"pullRequestId": 2, "description": "AB#1", "sourceRefName": "refs/heads/ai/1-x", "creationDate": "1"},
            {"pullRequestId": 3, "title": "fix AB#1", "sourceRefName": "refs/heads/ai/1-y", "creationDate": "2"}]}
        with mock.patch.object(http, "request", return_value=prs) as r:
            pr = self.r.find_pr(1)
        self.assertEqual(pr, {"id": 3, "source": "ai/1-y", "title": "fix AB#1",
                              "url": "https://dev.azure.com/o/P/_git/my%20repo/pullrequest/3"})
        self.assertIn("/repositories/my%20repo/pullrequests?searchCriteria.status=active", r.call_args.args[1])
        with mock.patch.object(http, "request", return_value=prs) as r:
            self.assertIsNone(self.r.find_pr(4, merged=True))
        self.assertIn("status=completed", r.call_args.args[1])

    def test_pr_comments_skip_system_comments(self):
        threads = {"value": [{"comments": [{"commentType": "system", "content": "vote"},
                                           {"commentType": "text", "content": "fix the test"}]},
                             {"comments": [{"commentType": "text", "content": ""}]}]}
        with mock.patch.object(http, "request", return_value=threads):
            self.assertEqual(self.r.pr_comments({"id": 3}), ["fix the test"])

    def test_dry_run_writes_nothing(self):
        r = scm.AzureRepos(config.Config(), ado.Ado("https://dev.azure.com/o", "P", dry_run=True))
        with mock.patch.object(http, "request") as req:
            self.assertEqual(r.create_pr("b", "main", "t", "x", 1)["url"], "(dry run)")
            r.comment_pr({"id": 1}, "x")
        req.assert_not_called()

    def test_push_sends_the_token_in_the_environment(self):
        with mock.patch.object(scm.gitutil, "push") as push:
            self.r.push("/repo", "ai/1-x")
        self.assertIn("bearer t", push.call_args.kwargs["env"]["GIT_CONFIG_VALUE_0"])


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.g = scm.GitHub(config.Config(repo_name="o/r", github_token="t"))

    def test_find_open_pr_and_comments(self):
        pulls = [{"number": 4, "title": "AB#5", "head": {"ref": "ai/5-x"}, "html_url": "u4", "created_at": "1"},
                 {"number": 6, "body": "AB#5", "head": {"ref": "ai/5-y"}, "html_url": "u6", "created_at": "2"}]
        with mock.patch.object(http, "request", return_value=pulls) as r:
            self.assertEqual(self.g.find_pr(5), {"id": 6, "source": "ai/5-y", "title": "", "url": "u6"})
        self.assertIn("/repos/o/r/pulls?state=open", r.call_args.args[1])
        self.assertEqual(r.call_args.args[2]["Authorization"], "Bearer t")
        with mock.patch.object(http, "request", return_value=[{"body": "a"}, {"body": ""}, {"body": "b"}]):
            self.assertEqual(self.g.pr_comments({"id": 6}, limit=1), ["b"])
        with mock.patch.object(http, "request", return_value=[]):
            self.assertIsNone(self.g.find_pr(5))

    def test_git_env_uses_the_github_token(self):
        value = self.g.git_env()["GIT_CONFIG_VALUE_0"]
        self.assertIn("basic " + base64.b64encode(b"x-access-token:t").decode(), value)

    def test_dry_run_writes_nothing(self):
        g = scm.GitHub(config.Config(repo_name="o/r", github_token="t"), dry_run=True)
        with mock.patch.object(http, "request") as req:
            self.assertEqual(g.create_pr("b", "main", "t", "x", 1)["url"], "(dry run)")
            g.comment_pr({"id": 1}, "x")
        req.assert_not_called()

    def test_get_scm(self):
        with self.assertRaisesRegex(RuntimeError, "GITHUB_TOKEN"):
            scm.get_scm(config.Config(provider="github"), None)
        self.assertIsInstance(scm.get_scm(config.Config(provider="github", github_token="t"), None), scm.GitHub)
        self.assertIsInstance(scm.get_scm(config.Config(), None), scm.AzureRepos)


if __name__ == "__main__":
    unittest.main()

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado, config, gitutil, guard, http, log, scm, textutil, tools  # noqa: E402
from scripts import dispatch, run_agent  # noqa: E402


class GuardTests(unittest.TestCase):
    def test_protected_paths_are_denied(self):
        for p in [".github/workflows/x.yml", "azure-pipelines.yml", "azure-pipelines-ci.yml", ".ai-fabric/a",
                  "sub/.env", "keys/server.pem", ".azure-pipelines/build.yml",
                  ".claude/agents/go-expert.md", ".claude/settings.json", "CLAUDE.md", "src/CLAUDE.md", "AGENTS.md"]:
            self.assertTrue(guard.check([p], deny=guard.DEFAULT_DENY), p)

    def test_normal_paths_pass(self):
        self.assertEqual(guard.check(["src/main.go", "openspec/changes/wi-1/tasks.md"], deny=guard.DEFAULT_DENY), [])

    def test_allow_list_restricts_spec_role(self):
        self.assertEqual(guard.check(["openspec/changes/wi-1/proposal.md"], allow=["openspec/**"]), [])
        self.assertEqual(len(guard.check(["src/a.py"], allow=["openspec/**"])), 1)


class TextTests(unittest.TestCase):
    def test_extract_json_fenced_and_bare(self):
        self.assertEqual(textutil.extract_json('x ```json\n{"a": 1}\n``` y'), {"a": 1})
        self.assertEqual(textutil.extract_json('noise {"a": {"b": 2}} tail'), {"a": {"b": 2}})
        with self.assertRaises(ValueError):
            textutil.extract_json("no json here")

    def test_tags_roundtrip(self):
        self.assertEqual(textutil.parse_tags("a; b ;c"), ["a", "b", "c"])
        self.assertEqual(textutil.join_tags(["a", "b"]), "a; b")

    def test_html_roundtrip_escapes(self):
        self.assertIn("&lt;script&gt;", textutil.to_html("<script>"))
        self.assertEqual(textutil.html_to_text("<p>Hi<br>there</p>").split(), ["Hi", "there"])

    def test_slug(self):
        self.assertEqual(textutil.slug("Add login: OAuth2 (v2)!"), "add-login-oauth2-v2")
        self.assertEqual(textutil.slug("***"), "task")


class ConfigTests(unittest.TestCase):
    def test_unexpanded_macro_is_unset(self):
        with mock.patch.dict(os.environ, {"MAX_CONCURRENT": "$(MAX_CONCURRENT)", "STATE_READY": "Go"}, clear=False):
            c = config.load()
            self.assertEqual(c.max_concurrent, 1)
            self.assertEqual(c.states["ready"], "Go")

    def test_provider_detection(self):
        with mock.patch.dict(os.environ, {"BUILD_REPOSITORY_PROVIDER": "GitHub"}, clear=False):
            os.environ.pop("REPO_PROVIDER", None)
            self.assertEqual(config.detect_provider(), "github")
        with mock.patch.dict(os.environ, {"BUILD_REPOSITORY_PROVIDER": "TfsGit"}, clear=False):
            os.environ.pop("REPO_PROVIDER", None)
            self.assertEqual(config.detect_provider(), "azuredevops")
        with mock.patch.dict(os.environ, {"REPO_PROVIDER": "github"}, clear=False):
            self.assertEqual(config.detect_provider(), "github")


class AdoTests(unittest.TestCase):
    def setUp(self):
        self.a = ado.Ado("https://dev.azure.com/o", "P", token="t")

    def test_claim_adds_tag_with_rev_test(self):
        item = {"id": 5, "rev": 7, "fields": {"System.Tags": "x"}}
        with mock.patch.object(self.a, "item", return_value=item), mock.patch.object(self.a, "patch") as p:
            self.assertTrue(self.a.claim(5, "agent:claimed"))
            ops = p.call_args[0][1]
            self.assertEqual(ops[0], {"op": "test", "path": "/rev", "value": 7})
            self.assertEqual(ops[1]["value"], "x; agent:claimed")

    def test_claim_refuses_when_already_claimed(self):
        item = {"id": 5, "rev": 7, "fields": {"System.Tags": "Agent:Claimed"}}
        with mock.patch.object(self.a, "item", return_value=item), mock.patch.object(self.a, "patch") as p:
            self.assertFalse(self.a.claim(5, "agent:claimed"))
            p.assert_not_called()

    def test_claim_lost_race_returns_false(self):
        first = {"id": 5, "rev": 7, "fields": {"System.Tags": ""}}
        second = {"id": 5, "rev": 8, "fields": {"System.Tags": "agent:claimed"}}
        with mock.patch.object(self.a, "item", side_effect=[first, second]), \
                mock.patch.object(self.a, "patch", side_effect=http.HttpError(412, "rev", "u")):
            self.assertFalse(self.a.claim(5, "agent:claimed"))

    def test_update_tags_removes_with_replace(self):
        item = {"id": 5, "rev": 7, "fields": {"System.Tags": "agent:claimed; go"}}
        with mock.patch.object(self.a, "item", return_value=item), mock.patch.object(self.a, "patch") as p:
            self.assertTrue(self.a.update_tags(5, add=["agent:needs-info"], remove=["agent:claimed"]))
            self.assertEqual(p.call_args[0][1], [{"op": "replace", "path": "/fields/System.Tags",
                                                  "value": "go; agent:needs-info"}])

    def test_update_tags_on_untagged_item_adds(self):
        item = {"id": 5, "rev": 7, "fields": {}}
        with mock.patch.object(self.a, "item", return_value=item), mock.patch.object(self.a, "patch") as p:
            self.a.update_tags(5, add=["agent:groomed"])
            self.assertEqual(p.call_args[0][1][0]["op"], "add")

    def test_dry_run_never_writes(self):
        d = ado.Ado("https://dev.azure.com/o", "P", token="t", dry_run=True)
        with mock.patch.object(http, "request") as r:
            d.patch(1, [])
            d.comment(1, "x")
            d.queue_pipeline("p", {"a": 1})
            r.assert_not_called()

    def test_wiql_quoting(self):
        self.assertEqual(ado.q("O'Brien"), "O''Brien")


class MarkTests(unittest.TestCase):
    def test_marked_prefixes_once(self):
        self.assertEqual(textutil.marked("hi"), "[ai-fabric] hi")
        self.assertEqual(textutil.marked(textutil.marked("hi")), "[ai-fabric] hi")

    def test_work_item_comment_is_marked(self):
        d = ado.Ado("https://dev.azure.com/o", "P", token="t")
        with mock.patch.object(http, "request") as r:
            d.comment(1, "done")
            self.assertTrue(r.call_args[0][3]["text"].startswith("[ai-fabric] done"))

    def test_github_pr_is_labelled_and_comments_marked(self):
        g = scm.GitHub(config.Config(repo_name="o/r", github_token="t"))
        pr = {"number": 7, "head": {"ref": "b"}, "html_url": "u"}
        with mock.patch.object(http, "request", side_effect=[pr, None, None]) as r:
            g.create_pr("b", "main", "t AB#1", "body", 1)
            g.comment_pr({"id": 7}, "review")
        self.assertTrue(r.call_args_list[1][0][1].endswith("/issues/7/labels"))
        self.assertEqual(r.call_args_list[1][0][3], {"labels": ["ai-fabric"]})
        self.assertTrue(r.call_args_list[2][0][3]["body"].startswith("[ai-fabric] review"))

    def test_github_label_failure_keeps_the_pr(self):
        g = scm.GitHub(config.Config(repo_name="o/r", github_token="t"))
        pr = {"number": 7, "head": {"ref": "b"}, "html_url": "u"}
        with mock.patch.object(http, "request", side_effect=[pr, http.HttpError(422, "label", "u")]):
            self.assertEqual(g.create_pr("b", "main", "t AB#1", "body", 1)["id"], 7)

    def test_azure_repos_pr_carries_the_label(self):
        d = ado.Ado("https://dev.azure.com/o", "P", token="t")
        a = scm.AzureRepos(config.Config(repo_name="r"), d)
        with mock.patch.object(http, "request", return_value={"pullRequestId": 3, "sourceRefName": "refs/heads/b"}) as r:
            a.create_pr("b", "main", "t", "body", 1)
            a.comment_pr({"id": 3}, "review")
        self.assertEqual(r.call_args_list[0][0][3]["labels"], [{"name": "ai-fabric"}])
        self.assertTrue(r.call_args_list[1][0][3]["comments"][0]["content"].startswith("[ai-fabric] review"))


class DispatchTests(unittest.TestCase):
    def test_wiql_excludes_claimed_and_reviewed(self):
        cfg = config.Config(project="My'Proj")
        q = dispatch.wiql(cfg, "pr_review", without_claim=True)
        self.assertIn("NOT CONTAINS 'agent:claimed'", q)
        self.assertIn("NOT CONTAINS 'agent:reviewed'", q)
        self.assertIn("My''Proj", q)
        self.assertIn("[System.State] = 'PR review'", q)

    def test_running_counts_claims_in_every_role_state(self):
        cfg = config.Config()
        claimed = {"Spec needed": [1], "Ready to build": [], "In progress": [2], "PR review": [3]}
        fake = mock.Mock()
        fake.wiql.side_effect = lambda q, top: next(v for k, v in claimed.items() if f"= '{k}'" in q)
        self.assertEqual(sorted(dispatch.claimed_ids(cfg, fake)), [1, 2, 3])
        self.assertTrue(all("CONTAINS 'agent:claimed'" in c.args[0] for c in fake.wiql.call_args_list))

    def test_claimed_spec_run_uses_the_only_slot(self):
        cfg = config.Config(max_concurrent=1)
        fake = mock.Mock()
        # #7 is claimed by a running spec agent, #8 waits for a spec.
        fake.wiql.side_effect = lambda q, top: (([8] if "NOT CONTAINS 'agent:claimed'" in q else [7])
                                                if "= 'Spec needed'" in q else [])
        fake.items.side_effect = lambda ids: [{"id": i, "fields": {}} for i in ids]
        with mock.patch.object(dispatch.config, "load", return_value=cfg), \
                mock.patch.object(dispatch.adomod, "Ado", return_value=fake):
            dispatch.main()
        fake.queue_pipeline.assert_not_called()


class ReviewMergedTests(unittest.TestCase):
    def test_review_of_an_already_merged_pr_marks_the_item_merged(self):
        cfg, ado_ = config.Config(), mock.Mock()
        scm_ = mock.Mock()
        scm_.find_pr.side_effect = lambda wid, merged=False: {"url": "https://example.invalid/pr/1"} if merged else None
        url = run_agent.run_review(cfg, ado_, scm_, {"id": 5, "fields": {}})
        self.assertEqual(url, "https://example.invalid/pr/1")
        ado_.set_state.assert_called_once_with(5, "Merged")
        ado_.update_tags.assert_called_once_with(5, remove=["agent:claimed"])

    def test_github_merged_lookup_skips_closed_unmerged(self):
        from aif import scm
        gh = scm.GitHub(mock.Mock(github_api="https://api.example.invalid", repo_name="o/r", github_token="t"))
        pulls = [{"number": 1, "title": "x AB#5", "merged_at": None, "head": {"ref": "a"}, "created_at": "2"},
                 {"number": 2, "title": "y AB#5", "merged_at": "2026-12-20T00:00:00Z", "head": {"ref": "b"}, "created_at": "1"}]
        with mock.patch.object(scm.http, "request", return_value=pulls) as req:
            self.assertEqual(gh.find_pr(5, merged=True)["id"], 2)
        self.assertIn("state=closed", req.call_args.args[1])


class SummaryTests(unittest.TestCase):
    def test_summary_file_and_upload_command(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print") as p:
            log.summary(d, "groom", ["| a | " + log.cell("x|y\nz") + " |"])
            path = os.path.join(d, "groom-summary.md")
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "| a | x\\|y z |\n")
            p.assert_called_once_with(f"##vso[task.uploadsummary]{path}", flush=True)

    def test_no_directory_writes_nothing(self):
        with mock.patch("builtins.print") as p:
            log.summary("", "groom", ["x"])
            p.assert_not_called()

    def test_item_url(self):
        self.assertEqual(ado.Ado("https://dev.azure.com/org/", "Open Line").item_url(5),
                         "https://dev.azure.com/org/Open%20Line/_workitems/edit/5")


class CommandEnvTests(unittest.TestCase):
    def test_secrets_are_scrubbed(self):
        base = {"PATH": "/bin", "SYSTEM_ACCESSTOKEN": "s", "GITHUB_TOKEN": "g", "ADO_PAT": "p",
                "AZURE_CONFIG_DIR": "/c", "AZURE_CLIENT_ID": "x", "GOFLAGS": "-mod=mod", "HOME": "/home/agent"}
        env = tools.scrubbed_env("/tmp/h", extra=["AZURE_CONFIG_DIR", "MY_VAR"], base=dict(base, MY_VAR="1"))
        for k in ("SYSTEM_ACCESSTOKEN", "GITHUB_TOKEN", "ADO_PAT", "AZURE_CONFIG_DIR", "AZURE_CLIENT_ID"):
            self.assertNotIn(k, env)  # AGENT_PASS_ENV cannot bring back a credential either
        self.assertEqual(env["HOME"], "/tmp/h")
        self.assertEqual(env["GOFLAGS"], "-mod=mod")
        self.assertEqual(env["MY_VAR"], "1")


class GitTests(unittest.TestCase):
    def test_changed_files_includes_untracked_and_renames(self):
        with tempfile.TemporaryDirectory() as d:
            def g(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t"] + list(a), cwd=d, check=True,
                               capture_output=True)
            g("init", "-q")
            open(os.path.join(d, "a.txt"), "w").write("1")
            g("add", "-A")
            g("commit", "-qm", "init")
            open(os.path.join(d, "new file.txt"), "w").write("x")
            g("mv", "a.txt", "b.txt")
            files = gitutil.changed_files(d)
            self.assertIn("new file.txt", files)
            self.assertIn("b.txt", files)
            self.assertIn("a.txt", files)  # old path of a rename is checked by the guard too
            self.assertTrue(gitutil.commit_all(d, "m"))
            self.assertFalse(gitutil.commit_all(d, "again"))

    def test_auth_env_does_not_use_argv(self):
        e = gitutil.auth_env("bearer", "tok")
        self.assertIn("AUTHORIZATION: bearer tok", e["GIT_CONFIG_VALUE_0"])


if __name__ == "__main__":
    unittest.main()

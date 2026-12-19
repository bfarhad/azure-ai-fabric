import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import ado, claude, config, gitutil, guard, http, textutil  # noqa: E402
from scripts import dispatch  # noqa: E402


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

    def test_dry_run_never_writes(self):
        d = ado.Ado("https://dev.azure.com/o", "P", token="t", dry_run=True)
        with mock.patch.object(http, "request") as r:
            d.patch(1, [])
            d.comment(1, "x")
            d.queue_pipeline("p", {"a": 1})
            r.assert_not_called()

    def test_wiql_quoting(self):
        self.assertEqual(ado.q("O'Brien"), "O''Brien")


class DispatchTests(unittest.TestCase):
    def test_wiql_excludes_claimed_and_reviewed(self):
        cfg = config.Config(project="My'Proj")
        q = dispatch.wiql(cfg, "pr_review", without_claim=True)
        self.assertIn("NOT CONTAINS 'agent:claimed'", q)
        self.assertIn("NOT CONTAINS 'agent:reviewed'", q)
        self.assertIn("My''Proj", q)
        self.assertIn("[System.State] = 'PR review'", q)


class ClaudeEnvTests(unittest.TestCase):
    def test_secrets_are_scrubbed(self):
        base = {"PATH": "/bin", "SYSTEM_ACCESSTOKEN": "s", "GITHUB_TOKEN": "g", "ADO_PAT": "p",
                "ANTHROPIC_FOUNDRY_API_KEY": "k", "AZURE_CONFIG_DIR": "/c"}
        cfg = config.Config(foundry_resource="res", sonnet_deployment="son")
        env = claude.build_env(cfg, "spec", base)
        self.assertNotIn("SYSTEM_ACCESSTOKEN", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("ADO_PAT", env)
        self.assertEqual(env["CLAUDE_CODE_USE_FOUNDRY"], "1")
        self.assertEqual(env["ANTHROPIC_FOUNDRY_RESOURCE"], "res")
        self.assertEqual(env["ANTHROPIC_DEFAULT_SONNET_MODEL"], "son")
        self.assertEqual(env["AZURE_CONFIG_DIR"], "/c")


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

"""scripts/groom.py and scripts/run_agent.py with Boards, the SCM and the model mocked. Git runs for real."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import config  # noqa: E402
from aif.agent import AgentResult  # noqa: E402
from scripts import groom, run_agent  # noqa: E402


def item(wid, title="Add login"):
    return {"id": wid, "fields": {"System.Title": title}}


class GroomTests(unittest.TestCase):
    def run_groom(self, cfg, verdicts, ids=(1, 2, 3, 4), queue=0):
        ado_ = mock.Mock()
        ado_.wiql.side_effect = lambda q, top: list(ids) if "Backlog" in q else [0] * queue
        ado_.items.side_effect = lambda i: [item(x, f"Item {x}") for x in i]
        ado_.item_url.side_effect = lambda wid: f"https://example.invalid/{wid}"
        res = AgentResult(True, text="```json\n" + json.dumps({"items": verdicts}) + "\n```")
        with mock.patch.object(groom.config, "load", return_value=cfg), \
                mock.patch.object(groom.adomod, "Ado", return_value=ado_), \
                mock.patch.object(groom.agent, "run", return_value=res) as run:
            groom.main()
        return ado_, run

    def test_backlog_query_skips_groomed_items(self):
        ado_ = mock.Mock()
        groom.backlog_ids(config.Config(project="P", area_path="P\\Team"), ado_)
        q = ado_.wiql.call_args.args[0]
        self.assertIn("NOT CONTAINS 'agent:groomed'", q)
        self.assertIn("[System.AreaPath] UNDER 'P\\Team'", q)

    def test_verdicts_become_comments_tags_and_promotions(self):
        cfg = config.Config(groom_auto_promote=True, groom_max_spec_queue=2, groom_create_children=True)
        verdicts = [{"id": 1, "verdict": "ready", "reason": "clear"},
                    {"id": 2, "verdict": "needs_info", "questions": ["Which browser?"]},
                    {"id": 3, "verdict": "too_big", "split": [{"title": "Part A"}, {"title": "Part B"}]},
                    {"id": 4, "verdict": "nonsense"}]
        ado_, run = self.run_groom(cfg, verdicts, queue=1)
        self.assertEqual(run.call_args.args[1], "groom")
        self.assertEqual([c.args[0] for c in ado_.comment.call_args_list], [1, 2, 3])  # #4 is left for the next run
        self.assertIn("Which browser?", ado_.comment.call_args_list[1].args[1])
        ado_.update_tags.assert_any_call(2, add=["agent:groomed", "agent:needs-info"])
        ado_.update_tags.assert_any_call(3, add=["agent:groomed", "agent:too-big"])
        ado_.set_state.assert_called_once_with(1, "Spec needed")  # one slot left in the spec queue
        self.assertEqual([c.args[2] for c in ado_.create_child.call_args_list], ["Part A", "Part B"])

    def test_full_spec_queue_promotes_nothing(self):
        cfg = config.Config(groom_auto_promote=True, groom_max_spec_queue=2)
        ado_, _ = self.run_groom(cfg, [{"id": 1, "verdict": "ready"}], ids=(1,), queue=2)
        ado_.set_state.assert_not_called()
        ado_.create_child.assert_not_called()

    def test_empty_backlog_calls_no_model(self):
        ado_, run = self.run_groom(config.Config(), [], ids=())
        run.assert_not_called()
        ado_.comment.assert_not_called()

    def test_failed_model_run_raises(self):
        with mock.patch.object(groom.agent, "run", return_value=AgentResult(False, reason="timed out")):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                groom.judge(config.Config(), [item(1)], [])


class EditRoleTests(unittest.TestCase):
    """run_edit_role from a real clone: what reaches the push, and what never does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        origin, self.repo = os.path.join(self.tmp.name, "origin.git"), os.path.join(self.tmp.name, "repo")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main"]
        subprocess.run(g + ["init", "-q", "--bare", origin], check=True)
        subprocess.run(g + ["clone", "-q", origin, self.repo], check=True, capture_output=True)
        with open(os.path.join(self.repo, "README.md"), "w") as f:
            f.write("x\n")
        for a in (["add", "-A"], ["commit", "-qm", "init"], ["push", "-q", "origin", "HEAD:main"]):
            subprocess.run(g + a, cwd=self.repo, check=True, capture_output=True)
        self.cfg = config.Config(repo_dir=self.repo)
        self.ado, self.scm = mock.Mock(), mock.Mock()
        self.scm.git_env.return_value = None
        self.scm.find_pr.return_value = None
        self.scm.create_pr.return_value = {"url": "https://example.invalid/pr/9"}

    def run_role(self, writes, role="implement", hook=False):
        def fake_run(cfg, role_, instructions, task, repo_dir, tools, allow=None):
            for path, text in writes.items():
                os.makedirs(os.path.dirname(os.path.join(repo_dir, path)) or repo_dir, exist_ok=True)
                with open(os.path.join(repo_dir, path), "w") as f:
                    f.write(text)
            if hook:
                with open(os.path.join(repo_dir, ".git", "hooks", "pre-push"), "w") as f:
                    f.write("#!/bin/sh\n")
            return AgentResult(True, text="Done.", input_tokens=10, output_tokens=5)
        with mock.patch.object(run_agent.agent, "run", side_effect=fake_run):
            return run_agent.run_edit_role(self.cfg, self.ado, self.scm, role, item(7))

    def test_allowed_change_is_committed_pushed_and_opened(self):
        url = self.run_role({"src/login.py": "ok\n"})
        self.assertEqual(url, "https://example.invalid/pr/9")
        self.scm.push.assert_called_once_with(self.repo, "ai/7-add-login")
        log = subprocess.run(["git", "log", "-1", "--name-only", "--format=%s"], cwd=self.repo,
                             capture_output=True, text=True).stdout
        self.assertIn("feat: Add login (AB#7)", log)
        self.assertIn("src/login.py", log)
        self.assertIn("AB#7", self.scm.create_pr.call_args.args[3])
        self.ado.set_state.assert_called_once_with(7, "PR review")
        self.ado.update_tags.assert_called_once_with(7, remove=["agent:claimed", "agent:reviewed"])

    def test_guarded_path_is_never_pushed(self):
        with self.assertRaisesRegex(RuntimeError, "path guard"):
            self.run_role({"src/a.py": "1\n", ".github/workflows/x.yml": "on: push\n"})
        self.scm.push.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".github")))  # discarded

    def test_spec_role_may_write_only_openspec(self):
        with self.assertRaisesRegex(RuntimeError, "path guard"):
            self.run_role({"src/a.py": "1\n"}, role="spec")
        self.scm.push.assert_not_called()

    def test_planted_hook_stops_the_push(self):
        with self.assertRaisesRegex(RuntimeError, "hooks changed"):
            self.run_role({"src/a.py": "1\n"}, hook=True)
        self.scm.push.assert_not_called()

    def test_no_change_is_a_failure(self):
        with self.assertRaisesRegex(RuntimeError, "without changing any files"):
            self.run_role({})
        self.scm.push.assert_not_called()

    def test_dry_run_does_not_push(self):
        self.cfg.dry_run = True
        self.run_role({"src/a.py": "1\n"})
        self.scm.push.assert_not_called()


class MainTests(unittest.TestCase):
    def test_failure_tags_the_item_and_releases_the_claim(self):
        cfg, ado_ = config.Config(), mock.Mock()
        ado_.item.return_value = item(5)
        with mock.patch.object(run_agent.config, "load", return_value=cfg), \
                mock.patch.object(run_agent.adomod, "Ado", return_value=ado_), \
                mock.patch.object(run_agent.scm, "get_scm"), \
                mock.patch.object(run_agent, "run_edit_role", side_effect=RuntimeError("boom")), \
                mock.patch.object(sys, "argv", ["run_agent.py", "--role", "implement", "--work-item", "5"]):
            with self.assertRaises(SystemExit):
                run_agent.main()
        ado_.set_state.assert_called_once_with(5, "In progress")
        ado_.update_tags.assert_called_once_with(5, add=["agent:needs-info"], remove=["agent:claimed"])
        self.assertIn("boom", ado_.comment.call_args.args[1])


if __name__ == "__main__":
    unittest.main()

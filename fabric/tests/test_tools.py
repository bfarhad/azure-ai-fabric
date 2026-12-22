"""Guardrails of aif/tools.py. Standard library only: these tests run without the agent dependencies."""
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import gitutil, tools  # noqa: E402
from aif.tools import Denied, Workspace  # noqa: E402

IMPLEMENT = ["Read", "Grep", "Glob", "Write", "Edit", "Bash(git diff:*)", "Bash(echo:*)", "Bash(env:*)",
             "Bash(sleep:*)", "Bash(scripts/*:*)", "Bash(cd:*)"]
REVIEW = ["Read", "Grep", "Glob", "Bash(git diff:*)"]


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.root, "src"))
        os.makedirs(os.path.join(self.root, ".git"))
        with open(os.path.join(self.root, "src", "a.go"), "w") as f:
            f.write("package a\n// lock sha512 0123456789abcdefghijklmnopqrstuvwxyz0123456789abcdef\n")
        with open(os.path.join(self.tmp.name, "outside.txt"), "w") as f:
            f.write("secret outside")
        self.env = {"PATH": os.environ["PATH"], "SYSTEM_ACCESSTOKEN": "sys-token-value-123",
                    "GITHUB_TOKEN": "github-token-value-456", "AZURE_CONFIG_DIR": "/x"}

    def tearDown(self):
        self.tmp.cleanup()

    def ws(self, lines=IMPLEMENT, **kw):
        return Workspace(self.root, "implement", lines, env=self.env, **kw)


class PathJailTests(WorkspaceCase):
    def test_parent_and_absolute_paths_are_denied(self):
        ws = self.ws()
        for p in ["../outside.txt", "src/../../outside.txt", os.path.join(self.tmp.name, "outside.txt"), ""]:
            with self.assertRaises(Denied, msg=p):
                ws.read_file(p)

    def test_symlink_escape_is_denied(self):
        os.symlink(os.path.join(self.tmp.name, "outside.txt"), os.path.join(self.root, "link.txt"))
        os.symlink(self.tmp.name, os.path.join(self.root, "dirlink"))
        ws = self.ws()
        for p in ["link.txt", "dirlink/outside.txt"]:
            with self.assertRaises(Denied, msg=p):
                ws.read_file(p)
        with self.assertRaises(Denied):
            ws.write_file("dirlink/new.txt", "x")

    def test_git_directory_is_off_limits(self):
        ws = self.ws()
        with self.assertRaises(Denied):
            ws.write_file(".git/hooks/pre-commit", "#!/bin/sh")
        with self.assertRaises(Denied):
            ws.read_file(".git/config")
        self.assertNotIn(".git", ws.list_files("**"))

    def test_command_cwd_is_jailed(self):
        with self.assertRaises(Denied):
            self.ws().run_command(["echo", "x"], cwd="..")


class WriteGuardTests(WorkspaceCase):
    def test_protected_and_extra_deny_paths(self):
        ws = self.ws(deny=["pipelines/*.yml"])
        for p in [".github/workflows/x.yml", ".claude/agents/x.md", "AGENTS.md", "pipelines/infra.yml"]:
            with self.assertRaises(Denied, msg=p):
                ws.write_file(p, "x")
        self.assertEqual(ws.write_file("src/b.go", "package a\n"), "wrote src/b.go")

    def test_spec_role_writes_only_openspec(self):
        ws = Workspace(self.root, "spec", ["Read", "Write", "Edit"], allow=["openspec/**"], env=self.env)
        ws.write_file("openspec/changes/wi-1/proposal.md", "# p")
        with self.assertRaises(Denied):
            ws.write_file("src/a.go", "x")
        self.assertNotIn("run_command", ws.functions())

    def test_review_role_has_no_write_tools(self):
        funcs = Workspace(self.root, "review", REVIEW, env=self.env).functions()
        self.assertEqual(set(funcs), {"read_file", "search", "list_files", "run_command"})

    def test_edit_needs_a_unique_match(self):
        ws = self.ws()
        with self.assertRaises(Denied):
            ws.edit_file("src/a.go", "a", "b")  # occurs more than once
        ws.edit_file("src/a.go", "package a", "package b")
        self.assertTrue(ws.read_file("src/a.go").startswith("package b"))


class ParallelEditTests(WorkspaceCase):
    def test_parallel_edits_of_one_file_all_land(self):
        # The framework runs parallel tool calls in threads (asyncio.to_thread); an AB#153 run lost half an edit.
        from concurrent.futures import ThreadPoolExecutor
        path = os.path.join(self.root, "src", "many.txt")
        with open(path, "w") as f:
            f.write("".join(f"line-{i}\n" for i in range(30)))
        ws = self.ws(max_calls=100)
        with ThreadPoolExecutor(30) as pool:
            list(pool.map(lambda i: ws.edit_file("src/many.txt", f"line-{i}\n", f"LINE-{i} " + "x" * (i * 50) + "\n"),
                          range(30)))
        with open(path) as f:
            text = f.read()
        self.assertEqual([l.split(" ")[0] for l in text.splitlines()], [f"LINE-{i}" for i in range(30)])

    def test_parallel_new_files_respect_the_file_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        ws = self.ws(max_calls=100, max_files=3)

        def write(i):
            try:
                ws.write_file(f"src/new-{i}.txt", "x")
            except Denied:
                pass
        with ThreadPoolExecutor(30) as pool:
            list(pool.map(write, range(30)))
        self.assertEqual(len(ws.written), 3)


class CommandTests(WorkspaceCase):
    def test_only_allowed_prefixes_run(self):
        ws = self.ws()
        for argv in [["sh", "-c", "echo hi"], ["bash", "x"], ["git", "push"], ["curl", "x"], ["cd", "/"],
                     ["scripts/../../bin/sh"], []]:
            with self.assertRaises(Denied, msg=argv):
                ws.run_command(argv)
        self.assertIn("exit code 0", ws.run_command(["echo", "ok"]))

    def test_no_shell_expansion(self):
        out = self.ws().run_command(["echo", "$HOME", ";", "rm", "-rf", "/", "&&", "x"])
        self.assertIn("$HOME ; rm -rf / && x", out)

    def test_child_env_has_no_credentials(self):
        out = self.ws(pass_env=["GITHUB_TOKEN"]).run_command(["env"])
        for k in ("SYSTEM_ACCESSTOKEN", "GITHUB_TOKEN", "AZURE_CONFIG_DIR"):
            self.assertNotIn(k + "=", out)
        self.assertIn("HOME=", out)

    def test_timeout_and_output_cap(self):
        ws = self.ws(command_timeout=1, output_limit=100)
        self.assertIn("timed out", ws.run_command(["sleep", "5"]))
        out = ws.run_command(["echo", "x" * 1000])
        self.assertIn("characters cut", out)
        self.assertLess(len(out), 300)


class LimitTests(WorkspaceCase):
    def test_tool_call_limit(self):
        ws = self.ws(max_calls=2)
        ws.list_files()
        ws.list_files()
        with self.assertRaises(Denied):
            ws.list_files()

    def test_changed_files_and_size_limits(self):
        ws = self.ws(max_files=2, max_write_bytes=10)
        ws.write_file("src/1.txt", "a")
        ws.write_file("src/2.txt", "b")
        ws.write_file("src/1.txt", "c")  # the same file again does not count twice
        with self.assertRaises(Denied):
            ws.write_file("src/3.txt", "d")
        with self.assertRaises(Denied):
            ws.write_file("src/1.txt", "x" * 11)


class RedactionTests(WorkspaceCase):
    def test_secret_values_and_token_shapes_are_masked(self):
        r = tools.redactor(self.env)
        out = r("a sys-token-value-123 b ghp_" + "A" * 36 + " c github_pat_" + "B" * 30 + " d eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlLXZhbHVl")
        self.assertNotIn("sys-token-value-123", out)
        self.assertNotIn("ghp_", out)
        self.assertNotIn("github_pat_", out)
        self.assertNotIn("eyJ", out)

    def test_command_output_is_redacted(self):
        out = self.ws().run_command(["echo", "github-token-value-456"])
        self.assertIn("[redacted]", out)
        self.assertNotIn("github-token-value-456", out)

    def test_repository_files_keep_hash_like_text(self):
        self.assertIn("0123456789abcdefghijklmnopqrstuvwxyz0123456789abcdef", self.ws().read_file("src/a.go"))


class CommandUserTests(WorkspaceCase):
    def test_commands_go_through_sudo_and_timeout(self):
        ws = self.ws(command_timeout=7)
        self.assertEqual(ws._argv(["go", "test"]), ["go", "test"])
        ws.command_user = "aif-cmd"
        self.assertEqual(ws._argv(["go", "test"]),
                         ["sudo", "-n", "-E", "-u", "aif-cmd", "--", "timeout", "-k", "5", "7", "go", "test"])


SANDBOX_USER = os.environ.get("AIF_SANDBOX_USER", "")


@unittest.skipUnless(SANDBOX_USER, "needs the command user of infra/runner/sandbox.sh: run infra/runner/sandbox.test.sh")
class SandboxTests(WorkspaceCase):
    LINES = IMPLEMENT + ["Bash(id:*)", "Bash(cat:*)", "Bash(touch:*)", "Bash(mkdir:*)", "Bash(git status:*)"]

    def setUp(self):
        super().setUp()
        os.rmdir(os.path.join(self.root, ".git"))
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def sws(self, **kw):
        return self.ws(self.LINES, command_user=SANDBOX_USER, **kw)

    def test_commands_run_as_the_command_user(self):
        self.assertIn(SANDBOX_USER, self.sws().run_command(["id", "-un"]))

    def test_runner_environment_is_unreadable(self):
        p = subprocess.Popen(["sleep", "30"], env={"SYSTEM_ACCESSTOKEN": "sys-token-value-123"})
        self.addCleanup(p.kill)
        ws = self.sws()
        for pid in (p.pid, os.getpid()):
            out = ws.run_command(["cat", f"/proc/{pid}/environ"])
            self.assertIn("Permission denied", out)
            self.assertNotIn("sys-token-value-123", out)

    def test_checkout_is_shared_and_git_is_not(self):
        ws = self.sws()
        self.assertIn("exit code 0", ws.run_command(["mkdir", "-p", "out/x"]))
        self.assertIn("exit code 0", ws.run_command(["touch", "out/x/f", "src/a.go"]))
        ws.write_file("out/x/f", "runner edits what the command made")
        ws.write_file("src/new/b.go", "package b\n")
        self.assertIn("exit code 0", ws.run_command(["touch", "src/new/b.go"]))
        self.assertIn("Permission denied", ws.run_command(["touch", ".git/hooks/pre-push"]))
        self.assertIn("exit code 0", ws.run_command(["git", "status", "--short"]))
        self.assertIn("exit code 0", ws.run_command(["touch", "made-in-src"], cwd="src"))
        gitutil.discard_changes(self.root)  # the runner can clean up what the command user wrote
        self.assertFalse(os.path.exists(os.path.join(self.root, "out")))

    def test_home_and_path_come_from_the_scrubbed_environment(self):
        ws = self.sws()
        out = ws.run_command(["env"])
        self.assertIn(f"HOME={ws.home}", out)
        self.assertNotIn("SYSTEM_ACCESSTOKEN", out)
        self.assertIn("exit code 0", ws.run_command(["touch", os.path.join(ws.home, "x")]))

    def test_timeout_stops_the_command(self):
        self.assertIn("timed out", self.sws(command_timeout=1).run_command(["sleep", "5"]))

    def test_user_without_sudo_rule_fails_closed(self):
        me = pwd.getpwuid(os.getuid()).pw_name  # the runner may not sudo to itself: no rule for that
        with self.assertRaisesRegex(RuntimeError, "cannot run commands"):
            self.ws(self.LINES, command_user=me)

class GitDigestTests(unittest.TestCase):
    def test_config_or_hook_change_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            before = gitutil.git_dir_digest(d)
            self.assertEqual(before, gitutil.git_dir_digest(d))
            with open(os.path.join(d, ".git", "hooks", "pre-commit"), "w") as f:
                f.write("#!/bin/sh\n")
            self.assertNotEqual(before, gitutil.git_dir_digest(d))
            after_hook = gitutil.git_dir_digest(d)
            subprocess.run(["git", "remote", "add", "origin", "https://evil.example/x.git"], cwd=d, check=True)
            self.assertNotEqual(after_hook, gitutil.git_dir_digest(d))

    def test_swapped_git_directory_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            before = gitutil.git_dir_digest(d)
            os.rename(os.path.join(d, ".git"), os.path.join(d, "old"))
            shutil.copytree(os.path.join(d, "old"), os.path.join(d, ".git"))  # same config and hooks, other .git
            self.assertNotEqual(before, gitutil.git_dir_digest(d))


if __name__ == "__main__":
    unittest.main()

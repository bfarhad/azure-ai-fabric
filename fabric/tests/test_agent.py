"""aif/agent.py with a scripted chat client instead of Foundry. Needs fabric/requirements.txt installed."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aif import agent, config  # noqa: E402

from agent_framework import (BaseChatClient, ChatMiddlewareLayer, ChatResponse, Content,  # noqa: E402
                             FunctionInvocationLayer, Message, UsageDetails)


class ScriptedClient(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
    """Returns the given responses in order and records the tools offered on each call."""

    def __init__(self, script, **kw):
        super().__init__(**kw)
        self.script = list(script)
        self.offered = []

    async def _next(self):
        return self.script.pop(0)

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        self.offered.append(sorted(t.name for t in (options.get("tools") or [])))
        self.max_tokens = options.get("max_tokens")
        self.results = [str(getattr(c, "result", "")) for m in messages for c in m.contents if c.type == "function_result"]
        return self._next()


def call(name, **args):
    return ChatResponse(messages=Message("assistant", [Content.from_function_call(f"c-{name}", name, arguments=args)]),
                        usage_details=UsageDetails(input_token_count=100, output_token_count=10))


def answer(text):
    return ChatResponse(messages=Message("assistant", [text]),
                        usage_details=UsageDetails(input_token_count=200, output_token_count=20))


class AgentRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".git"))
        os.makedirs(os.path.join(self.root, ".claude", "agents"))
        with open(os.path.join(self.root, ".claude", "agents", "go-expert.md"), "w") as f:
            f.write("---\nname: go-expert\ndescription: Go code\ntools: Read, Grep, Bash\n---\nYou are the Go expert.\n")
        self.cfg = config.Config(guard_deny=["pipelines/*.yml"])
        self.env = {"PATH": os.environ["PATH"], "GITHUB_TOKEN": "github-token-value-456"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_agent(self, script, lines, **kw):
        client = ScriptedClient(script, function_invocation_configuration=agent.limits(self.cfg, "implement"))
        res = agent.run(self.cfg, "implement", "Role rules.", "Task data.", self.root, lines, client=client,
                        env=self.env, **kw)
        return res, client

    def test_tool_call_then_answer(self):
        res, _ = self.run_agent([call("write_file", path="src/x.go", content="package x\n"),
                                 answer("done github-token-value-456")], ["Read", "Write"])
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.files, ["src/x.go"])
        self.assertTrue(os.path.exists(os.path.join(self.root, "src", "x.go")))
        self.assertEqual((res.input_tokens, res.output_tokens), (300, 30))
        self.assertNotIn("github-token-value-456", res.text)  # the final text is redacted too

    def test_denied_write_reaches_the_model_and_changes_nothing(self):
        res, client = self.run_agent([call("write_file", path="pipelines/infra.yml", content="x"), answer("gave up")],
                                ["Write"])
        self.assertTrue(res.ok)
        self.assertEqual(res.files, [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "pipelines")))
        self.assertTrue(any("DENIED" in r and "protected path" in r for r in client.results), client.results)

    def test_token_budget_stops_the_run(self):
        self.cfg.max_tokens = {"implement": 50}
        res, _ = self.run_agent([call("list_files"), call("list_files"), answer("never")], ["Glob"])
        self.assertFalse(res.ok)
        self.assertIn("token budget", res.reason)

    def test_reply_limit_is_sent(self):
        _, client = self.run_agent([answer("done")], ["Read"])
        self.assertEqual(client.max_tokens, agent.REPLY_MAX_TOKENS)

    def test_cut_off_reply_fails_the_run(self):
        cut = ChatResponse(messages=Message("assistant", []), finish_reason="length",
                           usage_details=UsageDetails(input_token_count=100, output_token_count=10))
        res, _ = self.run_agent([cut], ["Write"])
        self.assertFalse(res.ok)
        self.assertIn("cut off", res.reason)

    def test_experts_get_the_intersection_of_tools(self):
        res, client = self.run_agent([call("go_expert", task="look"), answer("expert done"), answer("all done")],
                                     ["Read", "Write", "Agent", "Bash(go test:*)"])
        self.assertTrue(res.ok, res.reason)
        parent, expert = client.offered[0], client.offered[1]
        self.assertIn("go_expert", parent)
        self.assertEqual(expert, ["read_file", "run_command"])  # Read and Bash of the parent; Grep it lacks, no Write

    def test_no_experts_without_the_agent_tool(self):
        _, client = self.run_agent([answer("done")], ["Read"])
        self.assertEqual(client.offered[0], ["read_file"])


class DeploymentTests(unittest.TestCase):
    def test_implement_model_follows_the_first_matching_tag(self):
        cfg = config.Config(opus_deployment="claude-opus", sonnet_deployment="claude-sonnet",
                            implement_model_by_tag=[("risk:high", "opus"), ("area:infra", "claude-sonnet")])
        cfg.models = {"implement": "claude-sonnet-55", "spec": "opus"}
        self.assertEqual(agent.deployment_for(cfg, "implement", ["area:infra", "Risk:High"]), "claude-opus")
        self.assertEqual(agent.deployment_for(cfg, "implement", ["area:infra"]), "claude-sonnet")
        self.assertEqual(agent.deployment_for(cfg, "implement", ["go"]), "claude-sonnet-55")
        self.assertEqual(agent.deployment_for(cfg, "spec", ["area:infra"]), "claude-opus")  # rules are for implement only


class ExpertTests(unittest.TestCase):
    def test_expert_tools_never_grow(self):
        parent = {"read_file": 1, "run_command": 2}
        self.assertEqual(agent.expert_tools(parent, ["Read", "Write", "Bash"]), {"read_file": 1, "run_command": 2})
        self.assertEqual(agent.expert_tools(parent, ["Write"]), {})
        self.assertEqual(agent.expert_tools(parent, None), parent)

    def test_deployment_for_tier(self):
        cfg = config.Config(sonnet_deployment="claude-sonnet", opus_deployment="claude-opus")
        self.assertEqual(agent.deployment_for(cfg, "spec"), "claude-opus")
        self.assertEqual(agent.deployment_for(cfg, "implement"), "claude-sonnet")


if __name__ == "__main__":
    unittest.main()

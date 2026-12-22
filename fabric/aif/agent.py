"""Run one agent role with Microsoft Agent Framework, Claude on Microsoft Foundry as the model.

The model is reached with an Entra token of the role's identity (no API key). The token is fetched once,
then the Azure CLI login is cleared, so a command the agent runs cannot reuse it. The agent only has the
tools in aif/tools.py; limits on turns, tool calls, tokens and time bound every run.
"""
import asyncio
import glob
import os
import re
import subprocess
import time
from dataclasses import dataclass, field

from . import log
from .tools import Denied, Workspace

SCOPE = "https://cognitiveservices.azure.com/.default"
EXPERT_TOOLS = {"Agent", "Task"}
# Per model reply. Without it the Anthropic client sends 1024, which cuts a write_file call in half.
REPLY_MAX_TOKENS = 16000  # non-streaming calls: the SDK refuses values above about 21k
# A 429 from the per-minute token limit needs up to 60 s. The SDK default of 2 retries waits about 1.5 s;
# 12 retries back off for 54-72 s in total (0.5 s doubling to 8 s, with jitter), or follow retry-after.
RATE_LIMIT_RETRIES = 12


@dataclass
class AgentResult:
    ok: bool
    text: str = ""
    reason: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    files: list = field(default_factory=list)


class BudgetExceeded(RuntimeError):
    pass


def deployment_for(cfg, role):
    tier = cfg.models.get(role, "sonnet")
    name = {"sonnet": cfg.sonnet_deployment, "opus": cfg.opus_deployment, "haiku": cfg.haiku_deployment}.get(tier)
    return name or tier  # a full deployment name may be given as the tier


def foundry_token(min_minutes):
    """One Entra token for the run, then `az account clear` so the CLI cache no longer holds a login."""
    from azure.identity import AzureCliCredential
    tok = AzureCliCredential().get_token(SCOPE)
    subprocess.run(["az", "account", "clear"], capture_output=True)
    if tok.expires_on - time.time() < min_minutes * 60:
        raise RuntimeError(f"the Entra token expires in less than {min_minutes} minutes; lower TIMEOUT_MINUTES")
    return tok.token


def foundry_client(cfg, role):
    from agent_framework.anthropic import AnthropicFoundryClient
    from anthropic import AsyncAnthropicFoundry
    if not cfg.foundry_resource:
        raise RuntimeError("FOUNDRY_RESOURCE is not set")
    token = foundry_token(cfg.timeout_minutes[role] + 5)
    sdk = AsyncAnthropicFoundry(resource=cfg.foundry_resource, azure_ad_token_provider=lambda: token,
                                max_retries=RATE_LIMIT_RETRIES)
    return AnthropicFoundryClient(model=deployment_for(cfg, role), anthropic_client=sdk,
                                  function_invocation_configuration=limits(cfg, role))


def limits(cfg, role):
    return {"max_iterations": cfg.max_turns[role], "max_function_calls": cfg.max_tool_calls,
            "max_duration_seconds": cfg.timeout_minutes[role] * 60, "max_consecutive_errors_per_request": 3}


def load_experts(repo_dir):
    """Expert subagents from `.claude/agents/*.md`: front matter (name, description, tools) and a prompt body."""
    experts = []
    for path in sorted(glob.glob(os.path.join(repo_dir, ".claude", "agents", "*.md"))):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        m = re.match(r"---\s*\n(.*?)\n---\s*\n(.*)", text, re.S)
        if not m:
            continue
        meta = dict(re.findall(r"^(\w+):\s*(.*)$", m.group(1), re.M))
        tools = [t.strip() for t in meta["tools"].split(",") if t.strip()] if meta.get("tools") else None
        experts.append({"name": meta.get("name") or os.path.basename(path)[:-3],
                        "description": meta.get("description", ""), "tools": tools, "prompt": m.group(2).strip()})
    return experts


def expert_tools(parent, wanted):
    """An expert gets the parent's tools, cut down to its own list; never more, and never other experts."""
    if wanted is None:
        return dict(parent)
    names = {"Read": "read_file", "Glob": "list_files", "Grep": "search", "Write": "write_file",
             "Edit": "edit_file", "Bash": "run_command"}
    keep = {names[w] for w in wanted if w in names}
    return {k: f for k, f in parent.items() if k in keep}


def run(cfg, role, instructions, task, repo_dir, tool_lines, allow=None, client=None, env=None):
    """Run the role: `instructions` is the role prompt (system), `task` the work item data (user message). Never raises for model or tool trouble: returns AgentResult(ok=False, reason=...)."""
    ws = Workspace(repo_dir, role, tool_lines, deny=cfg.guard_deny, allow=allow, pass_env=cfg.pass_env,
                   max_calls=cfg.max_tool_calls, max_files=cfg.max_files, max_write_bytes=cfg.max_write_bytes,
                   env=env, command_user=cfg.command_user)
    log.info(f"agent: role={role} deployment={deployment_for(cfg, role)} max_turns={cfg.max_turns[role]} "
             f"max_tokens={cfg.max_tokens[role]} timeout={cfg.timeout_minutes[role]}m tools={sorted(ws.functions())}")
    used = {"in": 0, "out": 0}
    try:
        client = client or foundry_client(cfg, role)
        res = asyncio.run(asyncio.wait_for(_run(cfg, role, instructions, task, ws, client, repo_dir, used),
                                           timeout=cfg.timeout_minutes[role] * 60 + 30))
    except asyncio.TimeoutError:
        res = AgentResult(False, reason=f"timed out after {cfg.timeout_minutes[role]} minutes")
    except BudgetExceeded as e:
        res = AgentResult(False, reason=str(e))
    except Exception as e:  # the runner reports the reason on the work item
        res = AgentResult(False, reason=f"agent failed: {type(e).__name__}: {e}")
    res.text, res.reason = ws.redact(res.text), ws.redact(res.reason)
    res.input_tokens, res.output_tokens = used["in"], used["out"]  # also counted when the run failed
    res.tool_calls, res.files = ws.calls, sorted(ws.written)
    log.info(f"agent: ok={res.ok} tokens in={res.input_tokens} out={res.output_tokens} tool_calls={res.tool_calls}")
    return res


async def _run(cfg, role, instructions, task, ws, client, repo_dir, used):
    from agent_framework import Agent, FunctionTool, chat_middleware, function_middleware

    max_tokens = cfg.max_tokens[role]

    @chat_middleware
    async def budget(ctx, call_next):
        if used["in"] + used["out"] >= max_tokens:
            raise BudgetExceeded(f"token budget of {max_tokens} used up")
        await call_next()
        u = getattr(ctx.result, "usage_details", None) or {}
        used["in"] += u.get("input_token_count") or 0
        used["out"] += u.get("output_token_count") or 0

    @function_middleware
    async def audit(ctx, call_next):
        start, outcome = time.monotonic(), "ok"
        try:
            await call_next()
        except Denied as e:
            outcome, ctx.result = "denied", f"DENIED: {e}"
        args = ws.redact(", ".join(f"{k}={str(v)[:80]!r}" for k, v in dict(ctx.arguments or {}).items()))
        log.info(f"tool {ctx.function.name}({args}) {outcome} {time.monotonic() - start:.1f}s")

    def as_tools(funcs):
        return [FunctionTool(name=n, description=(f.__doc__ or "").strip(), func=f) for n, f in funcs.items()]

    mw = [budget, audit]
    opts = {"max_tokens": REPLY_MAX_TOKENS}
    funcs = ws.functions()
    tools = as_tools(funcs)
    if ws.names & EXPERT_TOOLS:
        for e in load_experts(repo_dir):
            sub = Agent(client, e["prompt"], name=e["name"], description=e["description"],
                        tools=as_tools(expert_tools(funcs, e["tools"])), middleware=mw, default_options=opts)
            tools.append(FunctionTool(name=re.sub(r"\W", "_", e["name"]), func=_ask(sub),
                                      description=f"Ask the expert: {e['description']} Give it the part of the work "
                                                  "and all the context it needs; it returns its answer."))
    agent = Agent(client, instructions, name=f"aif-{role}", tools=tools, middleware=mw, default_options=opts)
    resp = await agent.run(task)
    if resp.finish_reason == "length":
        return AgentResult(False, text=resp.text or "",
                           reason=f"a model reply hit the limit of {REPLY_MAX_TOKENS} tokens and was cut off")
    return AgentResult(True, text=resp.text or "")


def _ask(sub):
    async def ask(task: str) -> str:
        return (await sub.run(task)).text or ""
    return ask

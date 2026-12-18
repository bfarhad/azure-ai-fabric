"""Run Claude Code headless and return a parsed result.

Claude Code is started with a scrubbed environment: it receives model access settings but none of
the pipeline tokens, so a prompt-injected agent cannot read credentials from its environment.
"""
import json
import os
import subprocess
from dataclasses import dataclass

from . import log

PASS_ENV = {
    "PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER", "SHELL", "TZ",
    "AZURE_CONFIG_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
}
PASS_PREFIXES = ("CLAUDE_CODE_", "ANTHROPIC_", "LC_")


@dataclass
class ClaudeResult:
    ok: bool
    text: str = ""
    reason: str = ""
    cost_usd: float = 0.0
    turns: int = 0
    raw: dict = None


def scrubbed_env(base=None, extra=()):
    base = os.environ if base is None else base
    keep = PASS_ENV | set(extra)
    return {k: v for k, v in base.items() if k in keep or k.startswith(PASS_PREFIXES)}


def build_env(cfg, role, base=None):
    env = scrubbed_env(base, extra=_pass_list(base))
    if cfg.claude_provider == "foundry":
        env["CLAUDE_CODE_USE_FOUNDRY"] = "1"
        if cfg.foundry_resource:
            env["ANTHROPIC_FOUNDRY_RESOURCE"] = cfg.foundry_resource
        if cfg.sonnet_deployment:
            env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = cfg.sonnet_deployment
        if cfg.opus_deployment:
            env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = cfg.opus_deployment
        if cfg.haiku_deployment:
            env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = cfg.haiku_deployment
    return env


def _pass_list(base):
    base = os.environ if base is None else base
    return [x.strip() for x in base.get("CLAUDE_PASS_ENV", "").split(",") if x.strip()]


def run_claude(cfg, role, prompt, cwd, tools, base_env=None):
    cmd = [cfg.claude_bin, "-p", "--output-format", "json", "--max-turns", str(cfg.max_turns[role])]
    if tools:
        cmd += ["--allowedTools", ",".join(tools)]
    model = cfg.models.get(role)
    if model:
        cmd += ["--model", model]
    timeout = cfg.timeout_minutes[role] * 60
    log.info(f"claude: role={role} model={model} max_turns={cfg.max_turns[role]} timeout={timeout}s tools={len(tools)}")
    try:
        p = subprocess.run(cmd, input=prompt, cwd=cwd, env=build_env(cfg, role, base_env),
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ClaudeResult(False, reason=f"timed out after {cfg.timeout_minutes[role]} minutes")
    except FileNotFoundError:
        return ClaudeResult(False, reason=f"'{cfg.claude_bin}' not found: install @anthropic-ai/claude-code")
    raw = None
    try:
        raw = json.loads(p.stdout)
    except (json.JSONDecodeError, ValueError):
        pass
    if p.returncode != 0 and raw is None:
        return ClaudeResult(False, reason=f"claude exited with {p.returncode}: {(p.stderr or p.stdout)[:400]}")
    if not isinstance(raw, dict):
        return ClaudeResult(True, text=p.stdout.strip(), raw=None)
    res = ClaudeResult(
        ok=not raw.get("is_error", False) and raw.get("subtype", "success") == "success",
        text=str(raw.get("result", "")),
        cost_usd=float(raw.get("total_cost_usd") or 0),
        turns=int(raw.get("num_turns") or 0),
        raw=raw,
    )
    if not res.ok:
        res.reason = f"claude reported {raw.get('subtype', 'an error')}: {res.text[:300]}"
    return res

"""Path guard: what an agent is allowed to change, checked on the real diff before anything is pushed.

The agent never holds git credentials; this runner does the push, and only after this check passes.
"""
import re

DEFAULT_DENY = [
    ".git/**",
    ".github/**",
    ".azuredevops/**",
    ".azure-pipelines/**",
    "azure-pipelines*.yml",
    "azure-pipelines*.yaml",
    ".ai-fabric/**",
    # agent rules and expert subagents: an agent that rewrites them would steer every later run
    ".claude/**",
    "**/CLAUDE.md",
    "**/AGENTS.md",
    "**/ai-fabric*.yml",
    "**/ai-fabric*.yaml",
    "**/.env",
    "**/.env.*",
    "**/*.pem",
    "**/*.pfx",
    "**/*.key",
]


def _rx(glob):
    i, out = 0, ""
    while i < len(glob):
        if glob.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if glob.startswith("**", i):
            out += ".*"
            i += 2
            continue
        c = glob[i]
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def matches(path, globs):
    p = path.replace("\\", "/").lstrip("./") if path.startswith("./") else path.replace("\\", "/")
    return any(_rx(g).match(p) for g in globs)


def check(changed, allow=None, deny=()):
    """Return a list of problems; empty means the change is acceptable."""
    problems = []
    for path in changed:
        if matches(path, list(deny)):
            problems.append(f"{path}: is a protected path")
        elif allow is not None and not matches(path, allow):
            problems.append(f"{path}: is outside the paths this role may change")
    return problems

"""Git helpers. Credentials are passed through GIT_CONFIG_* environment variables, never on the command line."""
import base64
import hashlib
import os
import subprocess


class GitError(RuntimeError):
    pass


# The runner's git never runs hooks or an fsmonitor, even if a command the agent ran planted one in .git/.
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]


def git(args, cwd, check=True, env=None):
    e = dict(os.environ)
    e["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        e.update(env)
    p = subprocess.run(["git"] + SAFE + list(args), cwd=cwd, env=e, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args[:2])} failed: {p.stderr.strip()[:500]}")
    return p.stdout


def auth_env(scheme, secret):
    """scheme 'bearer' sends the secret as a bearer token; 'basic' base64-encodes 'user:password'."""
    if scheme == "basic":
        value = "basic " + base64.b64encode(secret.encode()).decode()
    else:
        value = "bearer " + secret
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": "AUTHORIZATION: " + value,
    }


def fetch(cwd, env=None):
    git(["fetch", "--prune", "origin"], cwd, env=env)


def remote_branch_exists(cwd, branch, env=None):
    out = git(["ls-remote", "--heads", "origin", branch], cwd, env=env)
    return bool(out.strip())


def checkout_branch(cwd, branch, start_point):
    git(["checkout", "-f", "-B", branch, start_point], cwd)
    git(["clean", "-fdq"], cwd)


def changed_files(cwd):
    """Paths with uncommitted changes, including untracked files."""
    out = git(["status", "--porcelain", "-z", "--untracked-files=all"], cwd)
    tokens = out.split("\0")
    files, i = [], 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        files.append(path)
        if status[0] in "RC":  # rename or copy: the next token is the original path
            if i < len(tokens) and tokens[i]:
                files.append(tokens[i])
            i += 1
    return files


def discard_changes(cwd):
    git(["checkout", "-f", "--", "."], cwd, check=False)
    git(["clean", "-fdq"], cwd)


def commit_all(cwd, message, name="AI Fabric Bot", email="ai-fabric@users.noreply.local"):
    git(["add", "-A"], cwd)
    if subprocess.run(["git"] + SAFE + ["diff", "--cached", "--quiet"], cwd=cwd).returncode == 0:
        return False  # nothing staged
    git(["-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", message], cwd)
    return True


def push(cwd, branch, env=None):
    git(["push", "origin", f"HEAD:refs/heads/{branch}"], cwd, env=env)


def git_dir_digest(cwd):
    """Hash of .git/config, .git/info and .git/hooks. A command the agent runs could otherwise point the remote
    at another host (the push token would follow) or plant a hook."""
    h = hashlib.sha256()
    base = os.path.join(cwd, ".git")
    st = os.stat(base)  # a command that may write the checkout root could swap in a copied .git
    h.update(f"{st.st_ino}:{st.st_uid}\0".encode())
    paths = ["config"]
    for d in ("info", "hooks"):
        if os.path.isdir(os.path.join(base, d)):
            paths += [os.path.join(d, n) for n in sorted(os.listdir(os.path.join(base, d)))]
    for rel in paths:
        path = os.path.join(base, rel)
        if os.path.isfile(path):
            with open(path, "rb") as f:
                h.update(rel.encode() + b"\0" + f.read())
    return h.hexdigest()

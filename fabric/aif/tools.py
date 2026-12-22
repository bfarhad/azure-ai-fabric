"""The tools an agent may call, and the guardrails inside them.

Every check happens in the tool itself, before anything touches the disk or starts a process, so a
prompt-injected model can ask for anything and still only get what its role allows:

- paths stay inside the checkout (no `..`, no absolute paths, no symlink escape, never `.git/`);
- writes obey the path guard and the role's allow list;
- commands run without a shell, only when they start with an allowed prefix, with a scrubbed environment,
  a timeout and capped output;
- per-run limits on tool calls, files written and bytes per write;
- every result is redacted before the model, the log or a pull request sees it.

The runner still checks the real diff afterwards (scripts/run_agent.py): commands such as `go test`
run code that can write files, which no tool-time check can see.
"""
import fnmatch
import grp
import os
import re
import stat
import subprocess
import tempfile
import threading

from . import guard

# Environment a command may see. Everything else (SYSTEM_ACCESSTOKEN, GITHUB_TOKEN, ADO_*, AZURE_*, ...) is dropped.
PASS_ENV = {"PATH", "LANG", "LC_ALL", "TZ", "GOPATH", "GOCACHE", "GOMODCACHE", "GOFLAGS", "GOPROXY",
            "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "NPM_CONFIG_CACHE", "SSL_CERT_FILE", "SSL_CERT_DIR",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"}
NEVER_PASS = ("SYSTEM_ACCESSTOKEN", "GITHUB_TOKEN", "ADO_", "AZURE_", "AZP_", "ARM_", "IDENTITY_", "MSI_")

SECRET_ENV = ("SYSTEM_ACCESSTOKEN", "GITHUB_TOKEN", "ADO_PAT", "ADO_TOKEN", "AZP_TOKEN")
SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                         # GitHub classic tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),                       # GitHub fine-grained tokens
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWTs (Entra, System.AccessToken)
    re.compile(r"\b[a-z0-9]{52}\b"),                                   # Azure DevOps PAT (legacy format)
    re.compile(r"\b[A-Za-z0-9]{84}\b"),                                # Azure DevOps PAT (current format)
]


class Denied(Exception):
    """A tool call the role does not allow. The model sees the message and can try something else."""


def redactor(env=None):
    env = os.environ if env is None else env
    values = sorted({env[k] for k in SECRET_ENV if len(env.get(k, "")) >= 8}, key=len, reverse=True)

    def redact(text, patterns=True):
        """Known secret values always; token-shaped strings too, except in repository files, where they
        would be lock-file hashes far more often than secrets and the model would write the mask back."""
        text = str(text)
        for v in values:
            text = text.replace(v, "[redacted]")
        if patterns:
            for p in SECRET_PATTERNS:
                text = p.sub("[redacted]", text)
        return text
    return redact


def parse_tools(lines):
    """Tool names and command prefixes from a role's .tools lines. `Bash(go test:*)` allows `go test ...`."""
    names, prefixes = set(), []
    for line in lines:
        m = re.fullmatch(r"Bash\((.+?)(?::\*)?\)", line.strip())
        if not m:
            names.add(line.strip())
            continue
        words = m.group(1).split()
        if words and words[0] != "cd":  # the working directory is a parameter, not a command
            prefixes.append(words)
    return names, prefixes


def scrubbed_env(home, extra=(), base=None):
    base = os.environ if base is None else base
    keep = PASS_ENV | set(extra)
    env = {k: v for k, v in base.items() if k in keep and not k.startswith(NEVER_PASS)}
    env.update(HOME=home, TMPDIR=home, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
    return env


def share(root, home, user):
    """Give `user` (AGENT_COMMAND_USER) the checkout and the run's home through its group, which the runner user is
    a member of. .git is left as it is: commands can read it, never write it."""
    gid = grp.getgrnam(user).gr_gid
    os.umask(0o002)  # what the tools write later stays writable for that group
    os.chown(home, -1, gid)
    os.chmod(home, 0o2770)
    with open(os.path.join(home, ".gitconfig"), "w", encoding="utf-8") as f:
        f.write(f"[safe]\n\tdirectory = {root}\n")  # the checkout belongs to the runner user
    parent = os.path.dirname(root)
    while parent != os.path.dirname(parent):  # the command user must be able to reach the checkout: traverse only
        st = os.stat(parent)
        if st.st_uid == os.getuid():
            os.chmod(parent, stat.S_IMODE(st.st_mode) | 0o001)
        parent = os.path.dirname(parent)
    for d, dirs, files in os.walk(root):
        if d == root and ".git" in dirs:
            dirs.remove(".git")
        for p in [d] + [os.path.join(d, n) for n in files]:
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid():
                continue
            extra = 0o2070 if stat.S_ISDIR(st.st_mode) else 0o060 | (0o010 if st.st_mode & 0o100 else 0)
            os.chown(p, -1, gid)
            os.chmod(p, stat.S_IMODE(st.st_mode) | extra)


def _cap(text, limit):
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters cut] ...\n{text[-half:]}"


class Workspace:
    """One agent run in one checkout. Build the tool list with `functions()`."""

    def __init__(self, root, role, tool_lines, deny=(), allow=None, pass_env=(), max_calls=200, max_files=40,
                 max_write_bytes=200_000, command_timeout=300, output_limit=20_000, env=None, command_user=""):
        self.root = os.path.realpath(root)
        self.role = role
        self.names, self.prefixes = parse_tools(tool_lines)
        self.deny = list(guard.DEFAULT_DENY) + list(deny)
        self.allow = allow
        self.max_calls, self.max_files, self.max_write_bytes = max_calls, max_files, max_write_bytes
        self.command_timeout, self.output_limit = command_timeout, output_limit
        self.calls, self.written = 0, set()
        # The framework runs parallel tool calls in threads; two edits of one file must not overlap.
        self._write_lock = threading.Lock()
        self.home = tempfile.mkdtemp(prefix="aif-home-")
        self.env = scrubbed_env(self.home, pass_env, env)
        self.redact = redactor(env)
        self.command_user = command_user
        if command_user:
            share(self.root, self.home, command_user)
            p = subprocess.run(self._argv(["true"]), env=self.env, capture_output=True, text=True, timeout=30)
            if p.returncode:  # fail closed: never fall back to running commands as the runner user
                raise RuntimeError(f"AGENT_COMMAND_USER={command_user}: cannot run commands as that user: "
                                   f"{p.stderr.strip()[:300]}")

    def _argv(self, argv):
        """argv as AGENT_COMMAND_USER runs it. `timeout` runs as that user, so it can stop what the command
        started; the runner user cannot signal those processes."""
        if not self.command_user:
            return argv
        return ["sudo", "-n", "-E", "-u", self.command_user, "--",
                "timeout", "-k", "5", str(self.command_timeout)] + argv

    # ------------------------------------------------------------------ checks
    def _count(self):
        self.calls += 1
        if self.calls > self.max_calls:
            raise Denied(f"tool call limit of {self.max_calls} reached for this run")

    def _path(self, rel):
        if not rel or os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"):
            raise Denied(f"{rel!r}: use a path relative to the repository root, without '..'")
        full = os.path.realpath(os.path.join(self.root, rel))
        if full != self.root and not full.startswith(self.root + os.sep):
            raise Denied(f"{rel!r}: resolves outside the repository")
        rel_real = os.path.relpath(full, self.root).replace(os.sep, "/")
        if rel_real == ".git" or rel_real.startswith(".git/"):
            raise Denied(f"{rel!r}: the git directory is off limits")
        return full, rel_real

    def _writable(self, rel):
        full, rel_real = self._path(rel)
        problems = guard.check([rel_real], allow=self.allow, deny=self.deny)
        if problems:
            raise Denied(problems[0])
        if rel_real not in self.written and len(self.written) >= self.max_files:
            raise Denied(f"limit of {self.max_files} changed files reached for this run")
        return full, rel_real

    def _allowed_command(self, argv):
        for words in self.prefixes:
            if len(argv) >= len(words) and all(self._word_ok(a, w) for a, w in zip(argv, words)):
                return True
        return False

    @staticmethod
    def _word_ok(arg, word):
        if "*" not in word:
            return arg == word
        return ".." not in arg.split("/") and fnmatch.fnmatchcase(arg, word)

    # ------------------------------------------------------------------ tools
    def read_file(self, path: str) -> str:
        """Read a text file of the repository. `path` is relative to the repository root."""
        self._count()
        full, _ = self._path(path)
        with open(full, encoding="utf-8", errors="replace") as f:
            return self.redact(_cap(f.read(), self.output_limit * 5), patterns=False)

    def _files(self, pattern):
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d != ".git")
            for n in sorted(filenames):
                rel = os.path.relpath(os.path.join(dirpath, n), self.root).replace(os.sep, "/")
                if guard.matches(rel, [pattern]):
                    yield rel

    def list_files(self, pattern: str = "**") -> str:
        """List repository files whose path matches a glob such as `src/**/*.go`."""
        self._count()
        return self.redact(_cap("\n".join(self._files(pattern)), self.output_limit), patterns=False)

    def search(self, regex: str, pattern: str = "**") -> str:
        """Search file contents with a Python regular expression; returns `path:line: text` lines."""
        self._count()
        try:
            rx = re.compile(regex)
        except re.error as e:
            raise Denied(f"bad regular expression: {e}")
        hits = []
        for rel in self._files(pattern):
            try:
                with open(os.path.join(self.root, rel), encoding="utf-8", errors="replace") as f:
                    for i, line in enumerate(f, 1):
                        if rx.search(line):
                            hits.append(f"{rel}:{i}: {line.rstrip()[:300]}")
            except OSError:
                continue
        return self.redact(_cap("\n".join(hits), self.output_limit), patterns=False)

    def write_file(self, path: str, content: str) -> str:
        """Create or replace a file with the given content."""
        self._count()
        if len(content.encode()) > self.max_write_bytes:
            raise Denied(f"content is larger than {self.max_write_bytes} bytes")
        with self._write_lock:  # also guards the changed-file limit in _writable
            full, rel = self._writable(path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
            self.written.add(rel)
        return f"wrote {rel}"

    def edit_file(self, path: str, old: str, new: str) -> str:
        """Replace the one place where `old` occurs in a file with `new`. `old` must occur exactly once."""
        self._count()
        with self._write_lock:
            full, rel = self._writable(path)
            with open(full, encoding="utf-8") as f:
                text = f.read()
            n = text.count(old) if old else 0
            if n != 1:
                raise Denied(f"`old` occurs {n} times in {rel}; give a longer, unique piece of text")
            text = text.replace(old, new, 1)
            if len(text.encode()) > self.max_write_bytes:
                raise Denied(f"the file would be larger than {self.max_write_bytes} bytes")
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
            self.written.add(rel)
        return f"edited {rel}"

    def run_command(self, argv: list[str], cwd: str = ".") -> str:
        """Run one allowed command, for example ["go", "test", "./..."]. No shell: no pipes, `&&` or redirects."""
        self._count()
        if not argv or not all(isinstance(a, str) for a in argv):
            raise Denied("argv must be a non-empty list of strings")
        if not self._allowed_command(argv):
            allowed = ", ".join(" ".join(p) for p in self.prefixes) or "none"
            raise Denied(f"command not allowed for the {self.role} role. Allowed prefixes: {allowed}")
        workdir, _ = self._path(cwd) if cwd not in ("", ".") else (self.root, ".")
        try:
            p = subprocess.run(self._argv(argv), cwd=workdir, env=self.env, capture_output=True, text=True,
                               timeout=self.command_timeout + (10 if self.command_user else 0), shell=False,
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return f"timed out after {self.command_timeout} s"
        except FileNotFoundError:
            return f"{argv[0]}: command not found"
        if self.command_user and p.returncode == 124:  # `timeout` stopped it
            return f"timed out after {self.command_timeout} s"
        out = _cap((p.stdout or "") + (p.stderr or ""), self.output_limit)
        return self.redact(f"exit code {p.returncode}\n{out}")

    def functions(self):
        """The bound tool functions this role may use, keyed by tool name."""
        table = {"Read": self.read_file, "Glob": self.list_files, "Grep": self.search,
                 "Write": self.write_file, "Edit": self.edit_file}
        tools = {f.__name__: f for name, f in table.items() if name in self.names}
        if self.prefixes:
            tools["run_command"] = self.run_command
        return tools

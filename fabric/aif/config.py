"""Configuration, read from environment variables (the Azure DevOps variable group `ai-fabric`).

Every setting has a default, so the variable group only needs what differs from the defaults.
A value that still looks like an unexpanded pipeline macro, "$(NAME)", counts as unset: that is
what Azure Pipelines passes when a variable does not exist.
"""
import os
from dataclasses import dataclass, field

# Input plus output tokens per run. Every turn resends the conversation, so input dominates.
DEFAULT_MAX_TOKENS = {"groom": 300_000, "spec": 1_000_000, "implement": 3_000_000, "review": 1_000_000}

DEFAULT_STATES = {
    "backlog": "Backlog",
    "spec_needed": "Spec needed",
    "spec_review": "Spec review",
    "ready": "Ready to build",
    "in_progress": "In progress",
    "pr_review": "PR review",
    "merged": "Merged",
    "blocked": "Blocked",
}


def _get(name, default=""):
    v = os.environ.get(name)
    if v is None or v == "" or v.startswith("$("):
        return default
    return v


def _bool(name, default=False):
    v = _get(name, "")
    return default if v == "" else v.strip().lower() in ("1", "true", "yes", "y", "on")


def _int(name, default):
    try:
        return int(_get(name, str(default)))
    except ValueError:
        return default


def _list(name, default=()):
    v = _get(name, "")
    if not v:
        return list(default)
    return [x.strip() for x in v.split(",") if x.strip()]


def detect_provider():
    forced = _get("REPO_PROVIDER", "").lower()
    if forced in ("azuredevops", "github"):
        return forced
    # Azure Pipelines sets BUILD_REPOSITORY_PROVIDER: TfsGit, GitHub, GitHubEnterprise, ...
    p = _get("BUILD_REPOSITORY_PROVIDER", "TfsGit").lower()
    return "github" if p.startswith("github") else "azuredevops"


def find_repo_dir():
    explicit = _get("REPO_DIR", "") or _get("BUILD_REPOSITORY_LOCALPATH", "")
    if explicit and os.path.isdir(os.path.join(explicit, ".git")):
        return explicit
    ws = _get("PIPELINE_WORKSPACE", "")
    fabric = _get("FABRIC_DIR", "")
    if ws:
        src = os.path.join(ws, "s")
        if os.path.isdir(src):
            for name in sorted(os.listdir(src)):
                d = os.path.join(src, name)
                if os.path.isdir(os.path.join(d, ".git")) and os.path.abspath(d) != os.path.abspath(fabric or "/nonexistent"):
                    return d
    return explicit or os.getcwd()


@dataclass
class Config:
    org_url: str = ""
    project: str = ""
    token: str = ""
    pat: str = ""
    provider: str = "azuredevops"
    repo_name: str = ""
    repo_id: str = ""
    repo_dir: str = ""
    default_branch: str = "main"
    github_token: str = ""
    github_api: str = "https://api.github.com"
    states: dict = field(default_factory=lambda: dict(DEFAULT_STATES))
    tag_claimed: str = "agent:claimed"
    tag_reviewed: str = "agent:reviewed"
    tag_groomed: str = "agent:groomed"
    tag_needs_info: str = "agent:needs-info"
    tag_too_big: str = "agent:too-big"
    work_item_types: list = field(default_factory=lambda: ["Task", "User Story", "Product Backlog Item", "Bug", "Issue"])
    scope_tags: list = field(default_factory=list)
    area_path: str = ""
    agent_pipeline: str = "ai-fabric-agent"
    max_concurrent: int = 1
    claim_ttl_minutes: int = 90
    dry_run: bool = False
    # grooming
    groom_max_items: int = 15
    groom_auto_promote: bool = False
    groom_max_spec_queue: int = 2
    groom_create_children: bool = False
    groom_set_priority: bool = False
    child_type: str = "Task"
    # agents
    fabric_dir: str = ""
    foundry_resource: str = ""
    sonnet_deployment: str = ""
    opus_deployment: str = ""
    haiku_deployment: str = ""
    models: dict = field(default_factory=lambda: {"groom": "sonnet", "spec": "opus", "implement": "sonnet", "review": "sonnet"})
    implement_model_by_tag: list = field(default_factory=list)  # [(tag, model)], first tag the item has wins
    max_turns: dict = field(default_factory=lambda: {"groom": 12, "spec": 40, "implement": 80, "review": 40})
    timeout_minutes: dict = field(default_factory=lambda: {"groom": 15, "spec": 30, "implement": 45, "review": 25})
    max_tokens: dict = field(default_factory=lambda: dict(DEFAULT_MAX_TOKENS))
    max_tool_calls: int = 200
    max_files: int = 40
    max_write_bytes: int = 200_000
    pass_env: list = field(default_factory=list)
    guard_deny: list = field(default_factory=list)
    artifact_dir: str = ""

    def extra_tools(self, role):
        return _list(f"AGENT_EXTRA_TOOLS_{role.upper()}", [])


def load():
    org = (_get("ADO_ORG_URL") or _get("SYSTEM_COLLECTIONURI")).rstrip("/")
    states = {k: _get("STATE_" + k.upper(), v) for k, v in DEFAULT_STATES.items()}
    models = {r: _get("MODEL_" + r.upper(), d) for r, d in {"groom": "sonnet", "spec": "opus", "implement": "sonnet", "review": "sonnet"}.items()}
    turns = {r: _int("MAX_TURNS_" + r.upper(), d) for r, d in {"groom": 12, "spec": 40, "implement": 80, "review": 40}.items()}
    mins = {r: _int("TIMEOUT_MINUTES_" + r.upper(), d) for r, d in {"groom": 15, "spec": 30, "implement": 45, "review": 25}.items()}
    tokens = {r: _int("MAX_TOKENS_" + r.upper(), d) for r, d in DEFAULT_MAX_TOKENS.items()}
    c = Config(
        org_url=org,
        project=_get("ADO_PROJECT") or _get("SYSTEM_TEAMPROJECT"),
        token=_get("ADO_TOKEN") or _get("SYSTEM_ACCESSTOKEN"),
        pat=_get("ADO_PAT"),
        provider=detect_provider(),
        repo_name=_get("REPO_NAME") or _get("BUILD_REPOSITORY_NAME"),
        repo_id=_get("BUILD_REPOSITORY_ID"),
        repo_dir=find_repo_dir(),
        default_branch=_get("DEFAULT_BRANCH", "main"),
        github_token=_get("GITHUB_TOKEN"),
        github_api=_get("GITHUB_API_URL", "https://api.github.com").rstrip("/"),
        states=states,
        tag_claimed=_get("TAG_CLAIMED", "agent:claimed"),
        tag_reviewed=_get("TAG_REVIEWED", "agent:reviewed"),
        tag_groomed=_get("TAG_GROOMED", "agent:groomed"),
        tag_needs_info=_get("TAG_NEEDS_INFO", "agent:needs-info"),
        tag_too_big=_get("TAG_TOO_BIG", "agent:too-big"),
        work_item_types=_list("WORK_ITEM_TYPES", ["Task", "User Story", "Product Backlog Item", "Bug", "Issue"]),
        scope_tags=_list("SCOPE_TAGS", []),
        area_path=_get("AREA_PATH"),
        agent_pipeline=_get("AGENT_PIPELINE_NAME", "ai-fabric-agent"),
        max_concurrent=_int("MAX_CONCURRENT", 1),
        claim_ttl_minutes=_int("CLAIM_TTL_MINUTES", 90),
        dry_run=_bool("DRY_RUN", False),
        groom_max_items=_int("GROOM_MAX_ITEMS", 15),
        groom_auto_promote=_bool("GROOM_AUTO_PROMOTE", False),
        groom_max_spec_queue=_int("GROOM_MAX_SPEC_QUEUE", 2),
        groom_create_children=_bool("GROOM_CREATE_CHILDREN", False),
        groom_set_priority=_bool("GROOM_SET_PRIORITY", False),
        child_type=_get("CHILD_WORK_ITEM_TYPE", "Task"),
        fabric_dir=_get("FABRIC_DIR"),
        foundry_resource=_get("FOUNDRY_RESOURCE"),
        sonnet_deployment=_get("SONNET_DEPLOYMENT"),
        opus_deployment=_get("OPUS_DEPLOYMENT"),
        haiku_deployment=_get("HAIKU_DEPLOYMENT"),
        implement_model_by_tag=[tuple(x.strip() for x in p.split("=", 1)) for p in _list("MODEL_IMPLEMENT_BY_TAG") if "=" in p],
        models=models,
        max_turns=turns,
        timeout_minutes=mins,
        max_tokens=tokens,
        max_tool_calls=_int("MAX_TOOL_CALLS", 200),
        max_files=_int("MAX_FILES_CHANGED", 40),
        max_write_bytes=_int("MAX_WRITE_BYTES", 200_000),
        pass_env=_list("AGENT_PASS_ENV", []),
        guard_deny=_list("GUARD_DENY", []),
        artifact_dir=_get("BUILD_ARTIFACTSTAGINGDIRECTORY") or _get("ARTIFACT_DIR"),
    )
    return c

"""AI fabric: architecture picture used in the repository README.

Needs Graphviz (`dot`) and:  pip install diagrams==0.24.4
Run:                         python docs/architecture/architecture.py
Writes ai-fabric.png next to this file. Not part of the runtime (which stays standard-library only).
"""
from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.azure.compute import ContainerApps, ContainerRegistries
from diagrams.azure.devops import Boards, Pipelines, Repos
from diagrams.azure.identity import ManagedIdentities
from diagrams.azure.ml import CognitiveServices
from diagrams.azure.monitor import Monitor
from diagrams.azure.security import KeyVaults
from diagrams.onprem.client import User
from diagrams.onprem.vcs import Github

OUT = Path(__file__).parent / "ai-fabric"

WORK = "royalblue"     # work items: state, tags, comments
MODEL = "darkviolet"   # model calls with an Entra token
CODE = "seagreen"      # branches and pull requests, pushed by the runner
HUMAN = "firebrick"    # decisions only a person makes
SECRET = "darkorange"  # secrets read from Key Vault

with Diagram(
    "AI fabric: Azure Boards drives agents that open pull requests",
    filename=str(OUT),
    show=False,
    direction="LR",
    outformat="png",
    graph_attr={"fontsize": "24", "pad": "0.4", "nodesep": "0.5", "ranksep": "1.3", "splines": "spline", "labelloc": "t"},
    edge_attr={"fontsize": "13", "penwidth": "1.6"},
):
    human = User("You\napprove spec,\nmerge PR, release")

    with Cluster("Azure DevOps project"):
        boards = Boards("Azure Boards\nBacklog > Spec needed > Spec review >\nReady to build > In progress >\nPR review > Merged | Blocked")
        with Cluster("Pipelines (files in your repo, templates from this repo)"):
            dispatch = Pipelines("ai-fabric-dispatch\nschedule, no model call\nWIQL, claim tag")
            groom = Pipelines("ai-fabric-groom\ndaily backlog grooming")
            agent = Pipelines("ai-fabric-agent\none run per item:\nspec | implement | review")

    with Cluster("Code repository (GitHub or Azure Repos)"):
        repo = Github("main + branch policy\nopenspec/, AGENTS.md,\n.claude/agents/ experts")
        prs = Repos("spec PR / code PR\nAB#<id>, AI review comments")

    with Cluster("AI fabric resource group (infra/main.bicep)"):
        with Cluster("Self-hosted pool aif-agents"):
            runner = ContainerApps("Container Apps Job\nKEDA azure-pipelines scaler\n1 fresh agent per job, 0..N")
            acr = ContainerRegistries("registry\nrunner image by digest")
        with Cluster("Microsoft Foundry"):
            foundry = CognitiveServices("Foundry account + project\nClaude deployments\n(Sonnet, Opus), no keys")
        ids = ManagedIdentities("one identity per role\ngroom, spec, implement, review\nfederated with service connections")
        vault = KeyVaults("Key Vault\nazp-token, GITHUB_TOKEN")
        monitor = Monitor("Log Analytics, App Insights\noptional Grafana, budget")

    dispatch >> Edge(color=WORK, label="query + claim") >> boards
    dispatch >> Edge(color=WORK, label="queue run(role, item)") >> agent
    groom >> Edge(color=WORK, label="comment, tag, promote") >> boards
    agent >> Edge(label="job runs on") >> runner
    acr >> Edge(style="dashed") >> runner
    vault >> Edge(color=SECRET, style="dashed", label="PAT for scaler") >> runner
    runner >> Edge(color=MODEL, label="Agent Framework agent,\nguarded tools, Entra token") >> foundry
    ids >> Edge(color=MODEL, style="dashed", label="Foundry User") >> foundry
    runner >> Edge(color=CODE, label="path guard, then push\n+ open PR") >> prs
    prs >> Edge(color=CODE) >> repo
    runner >> Edge(color=WORK, label="state, comment") >> boards
    foundry >> Edge(style="dashed", label="logs, metrics") >> monitor
    human >> Edge(color=HUMAN, label="merge spec PR,\nmove to Ready to build") >> boards
    human >> Edge(color=HUMAN, label="review + merge") >> prs

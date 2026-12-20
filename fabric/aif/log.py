"""Logging helpers that render nicely in Azure Pipelines logs."""
import os
import sys


def info(msg):
    print(msg, flush=True)


def section(title):
    print(f"##[section]{title}", flush=True)


def warn(msg):
    print(f"##vso[task.logissue type=warning]{msg}", flush=True)


def error(msg):
    print(f"##vso[task.logissue type=error]{msg}", file=sys.stdout, flush=True)


def cell(text):
    """Make text safe for one markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def summary(directory, name, lines):
    """Show markdown lines on the run's Summary tab, which the build email links to. No directory: nothing."""
    if not directory:
        return
    path = os.path.join(directory, f"{name}-summary.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"##vso[task.uploadsummary]{path}", flush=True)

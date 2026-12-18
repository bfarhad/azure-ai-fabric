"""Logging helpers that render nicely in Azure Pipelines logs."""
import sys


def info(msg):
    print(msg, flush=True)


def section(title):
    print(f"##[section]{title}", flush=True)


def warn(msg):
    print(f"##vso[task.logissue type=warning]{msg}", flush=True)


def error(msg):
    print(f"##vso[task.logissue type=error]{msg}", file=sys.stdout, flush=True)

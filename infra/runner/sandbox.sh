#!/usr/bin/env bash
# Run as root at image build. Creates the user that runs the agent's commands (AGENT_COMMAND_USER) and lets the
# runner user start commands as it through sudo, and nothing else. The command user cannot read the runner's
# process environment (/proc/<pid>/environ is owner-only), where SYSTEM_ACCESSTOKEN and GITHUB_TOKEN live.
# Usage: sandbox.sh <runner user> [command user]
set -euo pipefail
runner=${1:?runner user}
cmd=${2:-aif-cmd}
useradd --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$cmd"
usermod -aG "$cmd" "$runner"  # the runner shares the checkout with the command user through this group
# SETENV: the runner passes its scrubbed environment (-E); umask 0002 keeps files the command writes editable
# by the runner; secure_path off so PATH (Go, Node) comes from that environment.
cat > "/etc/sudoers.d/$cmd" <<EOF
Defaults>$cmd !secure_path, umask=0002, umask_override
$runner ALL=($cmd) NOPASSWD:SETENV: ALL
EOF
chmod 0440 "/etc/sudoers.d/$cmd"
visudo -cqf "/etc/sudoers.d/$cmd"

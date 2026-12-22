# Self-hosted Azure Pipelines agent for the AI fabric, run as a Container Apps job (infra/runner.bicep).
# Versions are pinned here; change them in a reviewed change. Tests that need Docker cannot run in this image.
FROM ubuntu:24.04

ARG AGENT_VERSION=5.282.0
# published in the release notes of github.com/microsoft/azure-pipelines-agent (vsts-agent-linux-x64)
ARG AGENT_SHA256=d7a8f9cc0241dbd2d1b26b7ee225ca518fd07e62176aa04668ef1a90a9e41188
ARG NODE_VERSION=22.24.0
ARG NODE_SHA256=d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2
ARG GO_VERSION=1.27.5
ARG GO_SHA256=174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91
ARG BICEP_VERSION=v0.49.2
ARG AZ_CLI_VERSION=2.89.1

ENV DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/az/bin:/usr/local/go/bin:/usr/local/node/bin:$PATH

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl jq git make python3 python3-venv shellcheck sudo xz-utils \
 && rm -rf /var/lib/apt/lists/*

# Node and Go (the consumer repository's tests), Bicep: tarballs or binaries, checked by sha256 or pinned.
RUN curl -fsSL -o /tmp/node.tar.xz "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
 && echo "${NODE_SHA256}  /tmp/node.tar.xz" | sha256sum -c - \
 && mkdir -p /usr/local/node && tar -xJf /tmp/node.tar.xz -C /usr/local/node --strip-components=1 && rm /tmp/node.tar.xz
RUN curl -fsSL -o /tmp/go.tgz "https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz" \
 && echo "${GO_SHA256}  /tmp/go.tgz" | sha256sum -c - \
 && tar -C /usr/local -xzf /tmp/go.tgz && rm /tmp/go.tgz
RUN curl -fsSL -o /usr/local/bin/bicep "https://github.com/Azure/bicep/releases/download/${BICEP_VERSION}/bicep-linux-x64" \
 && chmod 0755 /usr/local/bin/bicep

# Azure CLI in its own virtual environment (the image has no apt repository for it)
RUN python3 -m venv /opt/az && /opt/az/bin/pip install --no-cache-dir "azure-cli==${AZ_CLI_VERSION}"

# The agent runs as a non-root user; the dependency script needs root, so it runs before USER.
RUN useradd --create-home --uid 1001 azp && mkdir /azp && chown azp /azp
# The agent's commands run as aif-cmd (fabric/aif/tools.py): they cannot read the runner's tokens in /proc.
COPY sandbox.sh /tmp/sandbox.sh
RUN /tmp/sandbox.sh azp aif-cmd && rm /tmp/sandbox.sh
ENV AGENT_COMMAND_USER=aif-cmd
WORKDIR /azp
RUN curl -fsSL -o /tmp/agent.tgz "https://download.agent.dev.azure.com/agent/${AGENT_VERSION}/vsts-agent-linux-x64-${AGENT_VERSION}.tar.gz" \
 && echo "${AGENT_SHA256}  /tmp/agent.tgz" | sha256sum -c - \
 && tar -xzf /tmp/agent.tgz && rm /tmp/agent.tgz \
 && ./bin/installdependencies.sh
COPY start.sh /azp/start.sh
RUN chmod 0755 /azp/start.sh && chown -R azp /azp
USER azp
ENTRYPOINT ["/azp/start.sh"]

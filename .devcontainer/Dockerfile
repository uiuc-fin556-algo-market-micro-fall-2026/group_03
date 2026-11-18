# Dev container for the research harness.
# Adapted from Anthropic's reference Claude Code dev container
# (github.com/anthropics/claude-code/.devcontainer) for Python 3.12 + uv.
# Changes from the reference are marked "harness:".

# harness: Node 22 LTS instead of 20 (20 is end-of-life); Debian bookworm pinned.
FROM node:22-bookworm

ARG TZ=UTC
ENV TZ="$TZ"

ARG CLAUDE_CODE_VERSION=latest

# Basic dev tools and the packages init-firewall.sh needs (iptables, ipset, iproute2, dnsutils, aggregate).
# harness: + make, curl, ca-certificates.
RUN apt-get update && apt-get install -y --no-install-recommends \
  less \
  git \
  procps \
  sudo \
  fzf \
  zsh \
  man-db \
  unzip \
  gnupg2 \
  gh \
  iptables \
  ipset \
  iproute2 \
  dnsutils \
  aggregate \
  jq \
  nano \
  vim \
  make \
  curl \
  ca-certificates \
  && apt-get clean && rm -rf /var/lib/apt/lists/*

# harness: uv (pinned), copied from the official image.
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /usr/local/bin/

# harness: gitleaks (pinned) for the pre-commit secret scan. Installed at build time because
# the firewall would block the download the upstream pre-commit hook does.
ARG GITLEAKS_VERSION=8.30.1
RUN ARCH=$(dpkg --print-architecture) && \
  case "$ARCH" in amd64) GL_ARCH=x64 ;; arm64) GL_ARCH=arm64 ;; *) echo "unsupported arch $ARCH" && exit 1 ;; esac && \
  curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${GL_ARCH}.tar.gz" \
    | tar -xz -C /usr/local/bin gitleaks && \
  gitleaks version

# Ensure default node user has access to /usr/local/share
RUN mkdir -p /usr/local/share/npm-global && \
  chown -R node:node /usr/local/share

ARG USERNAME=node

# Persist bash history.
RUN SNIPPET="export PROMPT_COMMAND='history -a' && export HISTFILE=/commandhistory/.bash_history" \
  && mkdir /commandhistory \
  && touch /commandhistory/.bash_history \
  && chown -R $USERNAME /commandhistory

# Set `DEVCONTAINER` environment variable to help with orientation (scripts/doctor.py checks it)
ENV DEVCONTAINER=true

# Create workspace and config directories and set permissions.
# harness: also the uv cache dir, so the named volume mounted there is owned by `node`.
RUN mkdir -p /workspace /home/node/.claude /home/node/.cache/uv && \
  chown -R node:node /workspace /home/node/.claude /home/node/.cache

WORKDIR /workspace

ARG GIT_DELTA_VERSION=0.18.2
RUN ARCH=$(dpkg --print-architecture) && \
  wget "https://github.com/dandavison/delta/releases/download/${GIT_DELTA_VERSION}/git-delta_${GIT_DELTA_VERSION}_${ARCH}.deb" && \
  sudo dpkg -i "git-delta_${GIT_DELTA_VERSION}_${ARCH}.deb" && \
  rm "git-delta_${GIT_DELTA_VERSION}_${ARCH}.deb"

# harness: loads /workspace/.env (if present) into every shell. Sourced from .bashrc and .zshrc below.
COPY load-env.sh /usr/local/share/harness/load-env.sh

# Set up non-root user
USER node

# Install global packages
ENV NPM_CONFIG_PREFIX=/usr/local/share/npm-global
ENV PATH=$PATH:/usr/local/share/npm-global/bin

# Set the default shell to zsh rather than sh
ENV SHELL=/bin/zsh

# Set the default editor and visual
ENV EDITOR=nano
ENV VISUAL=nano

# Default powerline10k theme
ARG ZSH_IN_DOCKER_VERSION=1.2.0
RUN sh -c "$(wget -O- https://github.com/deluan/zsh-in-docker/releases/download/v${ZSH_IN_DOCKER_VERSION}/zsh-in-docker.sh)" -- \
  -p git \
  -p fzf \
  -a "source /usr/share/doc/fzf/examples/key-bindings.zsh" \
  -a "source /usr/share/doc/fzf/examples/completion.zsh" \
  -a "export PROMPT_COMMAND='history -a' && export HISTFILE=/commandhistory/.bash_history" \
  -a "source /usr/local/share/harness/load-env.sh" \
  -x
RUN echo "source /usr/local/share/harness/load-env.sh" >> /home/node/.bashrc

# Install Claude
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}

# harness: Python 3.12, managed by uv, installed at build time (while the network is open).
# At runtime uv must not download interpreters (the firewall blocks it) and always uses 3.12.
# The virtualenv lives in the container, not in the bind-mounted repo: faster on Windows/macOS and
# keeps .venv out of cloud-synced folders. It is recreated by `make install` after a rebuild.
RUN uv python install 3.12
ENV UV_PYTHON=3.12 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/home/node/.venv \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/home/node/.cache/uv

# harness: Chromium for the phase 5 end-to-end test and screenshots (Playwright). Installed at build
# time because the firewall blocks browser downloads later. The version must match the playwright pin
# in pyproject.toml (a test checks this). The browser is downloaded as `node` into /ms-playwright;
# only its system libraries (apt, `install-deps`) need root, which uses node's Python 3.12 and a
# throwaway uv cache so nothing root-owned is left in node's cache.
ARG PLAYWRIGHT_VERSION=1.64.1
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
USER root
RUN mkdir -p /ms-playwright && chown node:node /ms-playwright
USER node
RUN uvx --from "playwright==${PLAYWRIGHT_VERSION}" playwright install chromium
USER root
RUN UV_CACHE_DIR=/tmp/uv-root-cache UV_PYTHON_INSTALL_DIR=/home/node/.local/share/uv/python \
    uvx --from "playwright==${PLAYWRIGHT_VERSION}" playwright install-deps chromium \
  && rm -rf /tmp/uv-root-cache \
  && chown -R node:node /home/node/.local/share/uv
USER node

# Copy and set up firewall script
COPY init-firewall.sh /usr/local/bin/
USER root
RUN chmod +x /usr/local/bin/init-firewall.sh && \
  echo "node ALL=(root) NOPASSWD: /usr/local/bin/init-firewall.sh" > /etc/sudoers.d/node-firewall && \
  chmod 0440 /etc/sudoers.d/node-firewall
# harness: login bash shells (bash -l) reset PATH via /etc/profile and would lose the npm-global bin dir,
# where `claude` lives. Re-add it for them.
RUN echo 'export PATH="$PATH:/usr/local/share/npm-global/bin"' > /etc/profile.d/npm-global.sh
USER node

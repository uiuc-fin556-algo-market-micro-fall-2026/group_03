#!/bin/bash
# Default-deny outbound firewall for the dev container.
# Adapted from Anthropic's reference script (github.com/anthropics/claude-code/.devcontainer/init-firewall.sh).
# Changes from the reference are marked "harness:". Do not loosen this without asking the team (CLAUDE.md).
# To allow a new domain: add it to a list below, then rebuild the container (or rerun this script with sudo).
set -euo pipefail  # Exit on error, undefined vars, and pipeline failures
IFS=$'\n\t'       # Stricter word splitting

# harness: fail closed. If the script exits with an error at any point, every default policy becomes DROP,
# so a failed setup leaves the container with NO outbound network instead of an open one.
fail_closed() {
    local rc=$?
    if [ "$rc" -ne 0 ]; then
        iptables -P INPUT DROP 2>/dev/null || true
        iptables -P FORWARD DROP 2>/dev/null || true
        iptables -P OUTPUT DROP 2>/dev/null || true
        iptables -C INPUT -i lo -j ACCEPT 2>/dev/null || iptables -I INPUT -i lo -j ACCEPT 2>/dev/null || true
        iptables -C OUTPUT -o lo -j ACCEPT 2>/dev/null || iptables -I OUTPUT -o lo -j ACCEPT 2>/dev/null || true
        echo "ERROR: firewall setup failed (exit $rc). Outbound network is now BLOCKED." \
             "Fix the error above, then rerun: sudo /usr/local/bin/init-firewall.sh" >&2
    fi
}
trap fail_closed EXIT

# 1. Extract Docker DNS info BEFORE any flushing
DOCKER_DNS_RULES=$(iptables-save -t nat | grep "127\.0\.0\.11" || true)

# Flush existing rules and delete existing ipsets
iptables -F
iptables -X
iptables -t nat -F
iptables -t nat -X
iptables -t mangle -F
iptables -t mangle -X
ipset destroy allowed-domains 2>/dev/null || true

# 2. Selectively restore ONLY internal Docker DNS resolution
if [ -n "$DOCKER_DNS_RULES" ]; then
    echo "Restoring Docker DNS rules..."
    iptables -t nat -N DOCKER_OUTPUT 2>/dev/null || true
    iptables -t nat -N DOCKER_POSTROUTING 2>/dev/null || true
    echo "$DOCKER_DNS_RULES" | xargs -L 1 iptables -t nat
else
    echo "No Docker DNS rules to restore"
fi

# First allow DNS and localhost before any restrictions
# Allow outbound DNS
iptables -A OUTPUT -p udp --dport 53 -j ACCEPT
# Allow inbound DNS responses
iptables -A INPUT -p udp --sport 53 -j ACCEPT
# Allow outbound SSH
iptables -A OUTPUT -p tcp --dport 22 -j ACCEPT
# Allow inbound SSH responses
iptables -A INPUT -p tcp --sport 22 -m state --state ESTABLISHED -j ACCEPT
# Allow localhost
iptables -A INPUT -i lo -j ACCEPT
iptables -A OUTPUT -o lo -j ACCEPT

# Create ipset with CIDR support
ipset create allowed-domains hash:net

# harness: on a rerun the default policies are still DROP (flushing rules doesn't reset policies), so the
# GitHub fetch below would time out. Allow replies, and HTTPS to api.github.com only, for that fetch.
# (api.github.com is inside the GitHub ranges allowed below anyway; nothing else is opened.)
iptables -A INPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
for ip in $(dig +short +tries=3 +time=3 A api.github.com | grep -E '^[0-9]{1,3}(\.[0-9]{1,3}){3}$'); do
    iptables -A OUTPUT -p tcp -d "$ip" --dport 443 -j ACCEPT
done

# Fetch GitHub meta information and aggregate + add their IP ranges
echo "Fetching GitHub IP ranges..."
# harness: retries, because a DNS hiccup (seen with Docker Desktop DNS on fast reruns) would otherwise fail the run.
gh_ranges=$(curl -s --retry 3 --retry-all-errors --retry-delay 2 https://api.github.com/meta)
if [ -z "$gh_ranges" ]; then
    echo "ERROR: Failed to fetch GitHub IP ranges"
    exit 1
fi

if ! echo "$gh_ranges" | jq -e '.web and .api and .git' >/dev/null; then
    echo "ERROR: GitHub API response missing required fields"
    exit 1
fi

echo "Processing GitHub IPs..."
while read -r cidr; do
    if [[ ! "$cidr" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}/[0-9]{1,2}$ ]]; then
        echo "ERROR: Invalid CIDR range from GitHub meta: $cidr"
        exit 1
    fi
    echo "Adding GitHub range $cidr"
    ipset add allowed-domains "$cidr"
done < <(echo "$gh_ranges" | jq -r '(.web + .api + .git)[]' | aggregate -q)

# Resolve a domain and add its IPv4 addresses to the allowlist.
# harness: factored into a function; second argument "optional" turns a resolve failure into a warning.
allow_domain() {
    local domain="$1" mode="${2:-required}"
    echo "Resolving $domain..."
    local ips
    ips=$(dig +tries=3 +time=3 +noall +answer A "$domain" | awk '$4 == "A" {print $5}')
    if [ -z "$ips" ]; then
        if [ "$mode" = "optional" ]; then
            echo "WARNING: Failed to resolve $domain (optional, skipped)"
            return 0
        fi
        echo "ERROR: Failed to resolve $domain"
        exit 1
    fi

    while read -r ip; do
        if [[ ! "$ip" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]]; then
            echo "ERROR: Invalid IP from DNS for $domain: $ip"
            exit 1
        fi
        echo "Adding $ip for $domain"
        ipset add -exist allowed-domains "$ip"
    done < <(echo "$ips")
}

# Reference allowlist: npm (Claude Code updates), Anthropic API, Claude Code telemetry, VS Code.
for domain in \
    "registry.npmjs.org" \
    "api.anthropic.com" \
    "sentry.io" \
    "statsig.com" \
    "marketplace.visualstudio.com" \
    "vscode.blob.core.windows.net" \
    "update.code.visualstudio.com"; do
    allow_domain "$domain"
done

# harness: Python packages (uv sync, pre-commit hook environments).
for domain in \
    "pypi.org" \
    "files.pythonhosted.org"; do
    allow_domain "$domain"
done

# harness: Claude subscription login (OAuth token exchange / refresh) used by `claude` and the harness's
# default `cli` LLM backend. Optional so a renamed or retired domain doesn't break container start.
for domain in \
    "claude.ai" \
    "console.anthropic.com" \
    "platform.claude.com" \
    "statsig.anthropic.com"; do
    allow_domain "$domain" optional
done

# ------------------------------------------------------------------------------------------------
# harness: LATER DATA SOURCES — DISABLED. Enabled only in the real-data phase (see docs/phases/).
# Uncomment the block (and add the chosen price-data vendor) when that phase asks for it.
# for domain in \
#     "api.elections.kalshi.com" \
#     "gamma-api.polymarket.com" \
#     "clob.polymarket.com"; do      # + <price data vendor>
#     allow_domain "$domain"
# done
# ------------------------------------------------------------------------------------------------

# Get host IP from default route
HOST_IP=$(ip route | grep default | cut -d" " -f3)
if [ -z "$HOST_IP" ]; then
    echo "ERROR: Failed to detect host IP"
    exit 1
fi

HOST_NETWORK=$(echo "$HOST_IP" | sed "s/\.[0-9]*$/.0\/24/")
echo "Host network detected as: $HOST_NETWORK"

# Set up remaining iptables rules
iptables -A INPUT -s "$HOST_NETWORK" -j ACCEPT
iptables -A OUTPUT -d "$HOST_NETWORK" -j ACCEPT

# Set default policies to DROP first
iptables -P INPUT DROP
iptables -P FORWARD DROP
iptables -P OUTPUT DROP

# First allow established connections for already approved traffic
iptables -A INPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m state --state ESTABLISHED,RELATED -j ACCEPT

# Then allow only specific outbound traffic to allowed domains
iptables -A OUTPUT -m set --match-set allowed-domains dst -j ACCEPT

# Explicitly REJECT all other outbound traffic for immediate feedback
iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited

# harness: the reference only filters IPv4. If the container has IPv6, block it too (loopback excepted),
# so nothing can go around the IPv4 allowlist.
if command -v ip6tables >/dev/null 2>&1 && ip6tables -L >/dev/null 2>&1; then
    echo "Blocking outbound IPv6 (loopback allowed)..."
    ip6tables -F
    ip6tables -A INPUT -i lo -j ACCEPT
    ip6tables -A OUTPUT -o lo -j ACCEPT
    ip6tables -A INPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
    ip6tables -P INPUT DROP
    ip6tables -P FORWARD DROP
    ip6tables -A OUTPUT -j REJECT
else
    echo "No usable ip6tables; skipping IPv6 rules"
fi

echo "Firewall configuration complete"
echo "Verifying firewall rules..."
if curl --connect-timeout 5 https://example.com >/dev/null 2>&1; then
    echo "ERROR: Firewall verification failed - was able to reach https://example.com"
    exit 1
else
    echo "Firewall verification passed - unable to reach https://example.com as expected"
fi

# Verify GitHub API access
if ! curl --connect-timeout 5 --retry 2 --retry-all-errors --retry-delay 2 https://api.github.com/zen >/dev/null 2>&1; then
    echo "ERROR: Firewall verification failed - unable to reach https://api.github.com"
    exit 1
else
    echo "Firewall verification passed - able to reach https://api.github.com as expected"
fi

# harness: verify PyPI access (uv sync needs it)
if ! curl --connect-timeout 5 --retry 2 --retry-all-errors --retry-delay 2 -sI https://pypi.org/simple/ >/dev/null 2>&1; then
    echo "ERROR: Firewall verification failed - unable to reach https://pypi.org"
    exit 1
else
    echo "Firewall verification passed - able to reach https://pypi.org as expected"
fi

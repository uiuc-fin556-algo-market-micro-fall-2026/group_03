"""`make doctor`: check that this machine's setup is ready to work on the harness.

Prints one ✅/❌ line per check, with a one-line fix hint for each ❌.
It NEVER prints a secret value: keys are reported only as "set" / "not set".
The Claude account email is shown on screen only; it is not logged or written anywhere.
Exit code is 1 if any check fails.
"""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = REPO_ROOT / ".env"
VALID_BACKENDS = ("", "cli", "api", "fake")  # empty means cli (see docs/decisions.md)


@dataclass
class Result:
    ok: bool
    label: str
    hint: str = ""


def _run(cmd: list[str], timeout: float = 20) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _env_file_values() -> dict[str, str | None]:
    # Values are only ever tested for emptiness, never printed.
    return dict(dotenv_values(ENV_FILE)) if ENV_FILE.is_file() else {}


def _setting(name: str) -> str:
    """A setting from the process environment, falling back to .env."""
    if name in os.environ:
        return os.environ[name]
    return _env_file_values().get(name) or ""


def _probe(url: str) -> str:
    """Classify a URL as 'reachable', 'blocked' or 'unclear'.

    reachable: any HTTP answer. blocked: refused / unreachable / timed out (what the firewall does).
    An SSL error means we did connect (the network let us through): 'unclear', not 'blocked'.
    """
    try:
        with urllib.request.urlopen(url, timeout=5):
            return "reachable"
    except urllib.error.HTTPError:
        return "reachable"
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLError):
            return "unclear"
        return "blocked" if isinstance(exc.reason, OSError) else "unclear"
    except OSError:  # ConnectionError, TimeoutError, socket errors raised outside URLError
        return "blocked"
    except Exception:
        return "unclear"


# --------------------------------------------------------------------------------- checks


def check_container() -> Result:
    ok = os.environ.get("DEVCONTAINER") == "true"
    hint = "open the repo in VS Code → Reopen in Container"
    return Result(ok, "running inside the dev container", hint)


def check_python() -> Result:
    v = sys.version_info
    ok = v[:2] == (3, 12)
    hint = "rebuild the container (Python 3.12 is set up there)"
    return Result(ok, f"Python {v.major}.{v.minor}.{v.micro}", hint)


def check_uv() -> Result:
    return Result(shutil.which("uv") is not None, "uv on PATH", "rebuild the container")


def check_claude() -> Result:
    claude = shutil.which("claude")
    if claude is None:
        return Result(False, "claude CLI on PATH", "rebuild the container")
    proc = _run([claude, "auth", "status", "--json"])
    if proc is None or proc.returncode not in (0, 1):
        return Result(False, "claude auth status", "run `claude auth status` to see the error")
    try:
        status = json.loads(proc.stdout)
    except json.JSONDecodeError:
        hint = "run `claude auth status --text`"
        return Result(False, "claude auth status (unreadable output)", hint)
    if not status.get("loggedIn"):
        return Result(False, "claude logged in", "run `claude` and log in with your Claude account")
    who = status.get("email") or "unknown account"
    method = status.get("authMethod") or "unknown"
    plan = status.get("subscriptionType") or "unknown plan"
    if method != "claude.ai":
        return Result(
            False,
            f"claude logged in as {who} via {method}, not a Claude subscription login",
            "run `claude auth logout`, then `claude` and log in with your Claude account",
        )
    return Result(True, f"claude logged in as {who} (subscription: {plan}) — check it's you")


def check_env_file() -> Result:
    return Result(ENV_FILE.is_file(), ".env exists", "run `cp .env.example .env`")


def check_backend() -> Result:
    backend = _setting("HARNESS_LLM_BACKEND").strip()
    shown = backend or "empty → cli"
    return Result(
        backend in VALID_BACKENDS,
        f"HARNESS_LLM_BACKEND is valid ({shown})",
        "set HARNESS_LLM_BACKEND in .env to cli, api or fake (or leave it empty)",
    )


def check_harness_api_key() -> Result:
    is_set = bool(_setting("HARNESS_ANTHROPIC_API_KEY").strip())
    backend = _setting("HARNESS_LLM_BACKEND").strip()
    if is_set:
        return Result(True, "HARNESS_ANTHROPIC_API_KEY: set")
    if backend == "api":
        return Result(
            False,
            "HARNESS_ANTHROPIC_API_KEY: not set, but HARNESS_LLM_BACKEND=api",
            "add the key to .env, or set HARNESS_LLM_BACKEND=cli",
        )
    return Result(True, "HARNESS_ANTHROPIC_API_KEY: not set (fine unless backend=api)")


def check_no_anthropic_api_key() -> Result:
    in_env = bool(os.environ.get("ANTHROPIC_API_KEY"))
    in_file = "ANTHROPIC_API_KEY" in _env_file_values()
    if not (in_env or in_file):
        return Result(True, "ANTHROPIC_API_KEY is not set (good: Claude uses your subscription)")
    where = " and ".join(w for w, on in (("environment", in_env), (".env", in_file)) if on)
    return Result(
        False,
        f"ANTHROPIC_API_KEY is set ({where}): Claude would bill the API, not your subscription",
        "remove it (use HARNESS_ANTHROPIC_API_KEY for the api backend), then open a new terminal",
    )


def check_precommit_hook() -> Result:
    proc = _run(["git", "rev-parse", "--git-path", "hooks/pre-commit"])
    hook = REPO_ROOT / proc.stdout.strip() if proc and proc.returncode == 0 else None
    ok = hook is not None and hook.is_file() and "pre-commit" in hook.read_text(errors="ignore")
    return Result(ok, "pre-commit hook installed", "run `make install`")


def check_firewall() -> Result:
    example = _probe("https://example.com")
    pypi = _probe("https://pypi.org/simple/")
    if example == "blocked" and pypi == "reachable":
        return Result(True, "firewall active (example.com blocked, pypi.org reachable)")
    if example != "blocked":
        hint = "run `sudo /usr/local/bin/init-firewall.sh`"
        return Result(False, f"firewall: example.com is not blocked ({example})", hint)
    hint = "rerun `sudo /usr/local/bin/init-firewall.sh` (CDN IPs change)"
    return Result(False, "firewall: pypi.org is not reachable", hint)


def check_git_clean_of_ignored() -> Result:
    proc = _run(["git", "ls-files", "--cached", "--ignored", "--exclude-standard"])
    if proc is None or proc.returncode != 0:
        return Result(False, "git ls-files", "is this a git checkout?")
    forced = [p for p in proc.stdout.splitlines() if p]
    if not forced:
        return Result(True, "no git-ignored files are tracked")
    return Result(
        False,
        f"{len(forced)} git-ignored file(s) tracked, e.g. {forced[0]}",
        "unstage/untrack with `git rm --cached <file>` and tell the team",
    )


CHECKS: list[Callable[[], Result]] = [
    check_container,
    check_python,
    check_uv,
    check_claude,
    check_env_file,
    check_backend,
    check_harness_api_key,
    check_no_anthropic_api_key,
    check_precommit_hook,
    check_firewall,
    check_git_clean_of_ignored,
]


def main() -> int:
    failed = 0
    for check in CHECKS:
        try:
            r = check()
        except Exception as exc:  # a broken check must not hide the others
            label = f"{check.__name__} crashed ({type(exc).__name__})"
            r = Result(False, label, "report this to the team")
        if r.ok:
            print(f"✅ {r.label}")
        else:
            failed += 1
            print(f"❌ {r.label}\n     fix: {r.hint}")
    print()
    print("All checks passed." if not failed else f"{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

# Sourced by every bash/zsh shell in the dev container (see Dockerfile).
# Loads /workspace/.env into the environment if it exists. Prints no values.
if [ -f /workspace/.env ]; then
  set -a
  . /workspace/.env
  set +a
fi

# ANTHROPIC_API_KEY makes Claude Code bill the API instead of your Claude subscription.
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  echo "WARNING: ANTHROPIC_API_KEY is set. Remove it (from .env or wherever it comes from);" \
       "the harness uses HARNESS_ANTHROPIC_API_KEY only. Run 'make doctor' for details." >&2
fi

#!/bin/zsh
# Start `homecenter run` under launchd. Secrets come from ~/.config/homecenter/env
# (e.g. export CRAFT_MCP_URL=...), never from this repository.
set -eu
[ -f "$HOME/.config/homecenter/env" ] && source "$HOME/.config/homecenter/env"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "${0:A:h}/../.."
exec uv run --no-sync homecenter run

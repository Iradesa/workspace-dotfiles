#!/bin/bash
# Pair after npm-bins links t3c. The local T3 service can start after dotfile apply.
# Keep t3mcp-local first: t3c makes its first pairing the default, and session-quota reuses that full-scope profile.
export PATH="$HOME/.local/bin:$PATH"
if command -v t3 >/dev/null && command -v t3c >/dev/null; then
  for name in t3mcp-local session-quota; do
    if [[ -x "$HOME/.local/bin/$name" ]]; then
      "$HOME/.local/bin/$name" --pair || true
    fi
  done
fi

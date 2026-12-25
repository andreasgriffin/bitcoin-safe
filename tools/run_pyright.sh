#!/usr/bin/env bash

if ! command -v pyright >/dev/null; then
    echo "pyright not installed, skipping..."
    exit 0
fi

# Keep the V8 heap bounded even on systems without a user systemd session.
export NODE_OPTIONS="${NODE_OPTIONS:+$NODE_OPTIONS }--max-old-space-size=768"
scope=()
if command -v systemd-run >/dev/null && systemd-run --user --scope --quiet true 2>/dev/null; then
    scope=(systemd-run --user --scope --quiet -p MemoryHigh=1400M -p MemoryMax=1600M -p MemorySwapMax=0)
fi

# A fresh process for each batch releases the type checker's accumulated state.
result=0
while (( $# )); do
    count=$(( $# < 20 ? $# : 20 ))
    "${scope[@]}" pyright "${@:1:count}" || result=$?
    shift "$count"
done
exit "$result"

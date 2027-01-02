#!/bin/bash
# Restart the Solana paper loop if it dies. Single instance via flock.
cd "$(dirname "$0")/.." || exit 1
exec 9>solana/.watchdog.lock
flock -n 9 || exit 0
while true; do
  python3 -u solana/paper_agents.py loop >> solana/loop.log 2>&1
  echo "$(date -u +%FT%TZ) [Watchdog] loop exited, restarting in 10s" >> solana/journal.log
  sleep 10
done

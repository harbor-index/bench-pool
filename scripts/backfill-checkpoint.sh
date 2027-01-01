#!/usr/bin/env bash
set -euo pipefail

: "${CHECKPOINT_KEY:?Set the BACKFILL_CHECKPOINT_KEY secret}"
archive="$RUNNER_TEMP/checkpoint.gpg"
cipher=(gpg --batch --pinentry-mode loopback --passphrase-fd 3 --no-symkey-cache)

case "$1" in
  save)
    mkdir -p data/raw
    tar -czf - "$WORK" data/raw |
      "${cipher[@]}" --symmetric --cipher-algo AES256 --compress-algo none \
        --output "$archive" 3<<<"$CHECKPOINT_KEY"
    ;;
  restore)
    if [[ ! "$CHECKPOINT" =~ ^[0-9]+$ ]]; then
      echo "::error::Enter the numeric checkpoint ID from the backfill summary."
      exit 1
    fi
    gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$CHECKPOINT/zip" > "$RUNNER_TEMP/download.zip"
    unzip -p "$RUNNER_TEMP/download.zip" checkpoint.gpg |
      "${cipher[@]}" --decrypt --output "$RUNNER_TEMP/progress.tar.gz" 3<<<"$CHECKPOINT_KEY"
    rm "$RUNNER_TEMP/download.zip"
    tar -xzf "$RUNNER_TEMP/progress.tar.gz"
    rm "$RUNNER_TEMP/progress.tar.gz"
    ;;
  *) exit 2 ;;
esac

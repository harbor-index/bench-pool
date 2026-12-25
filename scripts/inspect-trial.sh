#!/usr/bin/env bash
# Only an explicit checkpoint signal can advance this run. Never fetch or execute the new tree.
set -eu
for attempt in {1..75}; do
  message=$(gh api "repos/$GITHUB_REPOSITORY/commits?sha=$GITHUB_REF_NAME&per_page=1" --jq '.[0].commit.message' || true)
  if [[ "$message" == "Accept $1 checkpoint for $GITHUB_RUN_ID" ]]; then exit 0; fi
  sleep 20
done
echo 'No checkpoint approval received.'
exit 1

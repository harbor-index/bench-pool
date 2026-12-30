#!/usr/bin/env bash
set -euo pipefail
shopt -s nullglob

# Only publish catalogue files. Internal review records stay in the checkpoint.
cp "$WORK/ids.json" data/ids.json
for file in adapter.json adapter_prs.jsonl benchmarks.jsonl screen.jsonl found_links.jsonl profiles.jsonl harbor_status.jsonl \
            model_cards.json leaderboards.json release_reports.jsonl release_readings.jsonl \
            announcements.json boards.json harbor.json score_sources.jsonl score_reviews.jsonl verification.jsonl series.jsonl priority.jsonl; do
  rm -f data/state/"$file".part-*
  cp "$WORK/state/$file" "$WORK/state/$file".part-* data/state/
done
rm -f web/data/v2/evidence-*.json
cp "$WORK/site/meta.json" web/data/v2/
jq -r '.files | keys[]' "$WORK/site/meta.json" | while read -r file; do
  cp "$WORK/site/$file" web/data/v2/
done
python3 -m bp.site_check > data/bootstrap/profile-10.json
node --test tests/site-counts.mjs

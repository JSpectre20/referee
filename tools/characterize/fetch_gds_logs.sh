#!/bin/bash
# Fetch the flow's own run directory (the GDS_logs artifact) of build B, for the
# cross-checks in flow_logs.py. FOR THE GITHUB RUNNER ONLY: the zip is about 400 MB.
#
#   tools/characterize/fetch_gds_logs.sh <workdir>
#
# Only one artifact can be fetched, fixed here, not chosen by any input: build B's
# (gds run 51928981314) GDS_logs. Each check stops the script:
#   1. the run is a completed, successful run of .github/workflows/gds.yaml in this
#      repository
#   2. its artifact list has exactly one artifact named GDS_logs, with the id and the
#      SHA-256 digest recorded below (what GitHub listed on 1 January 2027)
#   3. the downloaded zip's SHA-256 equals that digest
#   4. only the files the cross-checks read are unzipped: the final DEF and SDC,
#      the sign-off STA step's reports and resolved.json (flow_logs.py lists them)
# Nothing from here is published as is: flow_logs.py writes derived reports only.
# Needs: gh (GH_TOKEN), unzip, sha256sum. Exit 0, or 2 on any failure.
set -u
RUN=51928981314
NAME=GDS_logs
ID=17907621316
DIGEST=sha256:5aa988a66567677c9cb9503483ce92fd8ce7d4c7c82c572f40586b150c4c443b
die() { echo "fetch_gds_logs.sh: $*"; exit 2; }
[ $# -eq 1 ] || { sed -n '2,19p' "$0"; exit 2; }
[ -n "${GITHUB_ACTIONS:-}" ] || die "runs on a GitHub runner only (the artifact is about 400 MB)"
repo="${GITHUB_REPOSITORY:-JSpectre20/referee}"
work="$1"
mkdir -p "$work" && [ -z "$(ls -A "$work")" ] || die "workdir $work must be new or empty"

gh api "repos/$repo/actions/runs/$RUN" --jq '[.path, .status, .conclusion, .repository.full_name] | join(",")' \
  > "$work/run.csv" || die "run $RUN not found"
[ "$(cat "$work/run.csv")" = ".github/workflows/gds.yaml,completed,success,$repo" ] \
  || die "run $RUN is not a successful gds.yaml run of $repo: $(cat "$work/run.csv")"
gh api --paginate "repos/$repo/actions/runs/$RUN/artifacts?per_page=100" \
  --jq '.artifacts[] | [.name, (.id | tostring), (.digest // "none"), (.expired | tostring)] | join(",")' \
  > "$work/artifacts.csv" || die "cannot list the artifacts of run $RUN"
grep -c "^$NAME," "$work/artifacts.csv" | grep -qx 1 || die "run $RUN does not have exactly one $NAME artifact"
line="$(grep "^$NAME," "$work/artifacts.csv")"
[ "$line" = "$NAME,$ID,$DIGEST,false" ] || die "$NAME of run $RUN is '$line', expected '$NAME,$ID,$DIGEST,false'"
gh api "repos/$repo/actions/artifacts/$ID/zip" > "$work/gds_logs.zip" || die "download failed"
got="sha256:$(sha256sum < "$work/gds_logs.zip" | cut -c1-64)"
[ "$got" = "$DIGEST" ] || die "digest mismatch: got $got, GitHub recorded $DIGEST"
echo "GDS_logs: run $RUN, artifact $ID, digest $DIGEST (checked)"
unzip -Z1 "$work/gds_logs.zip" > "$work/files.txt" || die "cannot list the zip"
mkdir "$work/logs"
grep -E '^(runs/)?wokwi/(final/(def|sdc)/[^/]+|resolved\.json|[0-9]+-openroad-stapostpnr/.*)$' "$work/files.txt" \
  > "$work/wanted.txt"
[ -s "$work/wanted.txt" ] || die "none of the expected files is in the zip"
# unzip takes member names as patterns: escape the pattern characters
sed 's/[][*?\\]/\\&/g' "$work/wanted.txt" | xargs -d '\n' unzip -q "$work/gds_logs.zip" -d "$work/logs" \
  || die "unzip failed"
rm -f "$work/gds_logs.zip"
echo "extracted $(wc -l < "$work/wanted.txt") files"

#!/bin/bash
# Fetch and check the inputs of the characterization of ONE named hardening run:
#
#   tools/characterize/fetch_run.sh <run_id> <workdir> [tt_submission zip]
#
#   <run_id>   a run of the gds workflow in this repository
#   <workdir>  an empty (or new) directory for everything
#   [zip]      a local copy of the run's tt_submission artifact (it must still
#              have the digest GitHub recorded for the run's artifact, which is
#              looked up and compared); default: download it
#
# Steps, each one stops the script on failure (the same checks as
# formal/netlist_eq/from_run.sh, whose provenance.py it reuses):
#   1. the run is a completed, successful run of .github/workflows/gds.yaml in this
#      repository; it has exactly one tt_submission artifact, with a SHA-256 digest
#   2. the zip's SHA-256 equals that digest; it is unzipped to <workdir>/art
#   3. every file git tracks under src/, and info.yaml, is in the artifact with the
#      same bytes (provenance.py), and two planted differences are reported
#   4. the commit the flow checked out (tt_submission/commit_id.json) is in this
#      repository, and its macro/ folder (the SRAM's LEF, GDS and liberty files,
#      which the artifact does not hold) is this checkout's
#   5. the pins: the artifact's flow, PDK and Tiny Tapeout tooling are the ones
#      given in EXPECT_FLOW, EXPECT_PDK_COMMIT and EXPECT_TT_TOOLS (environment;
#      the workflow sets them), when set
#   6. every PDK file the signoff STA read (sta_env.py pdk-files), plus the
#      standard-cell LEF, fetched from IHP-Open-PDK at the artifact's PDK commit
# It writes <workdir>/inputs.json: the run, the commits, the artifact's digest,
# the SHA-256 of every file used (netlist, SPEF, GDS, LEF, resolved.json,
# metrics.csv, pdk.json, commit_id.json, each PDK and macro file) and the pins.
# Needs: gh (authenticated: GH_TOKEN in CI), git, curl, unzip, python3, sha256sum.
# Exit 0 only if every step passes, else 2.
set -u
export LC_ALL=C
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
die() { echo "fetch_run.sh: $*"; exit 2; }
[ $# -ge 2 ] || { sed -n '2,32p' "$0"; exit 2; }
run="$1"
case "$run" in *[!0-9]*|"") die "run id must be a number: $run";; esac
for tool in gh git curl unzip python3 sha256sum; do
  command -v "$tool" > /dev/null || die "$tool not found"
done
repo="${GITHUB_REPOSITORY:-JSpectre20/referee}"
work="$2"
mkdir -p "$work" || die "cannot create $work"
work="$(cd "$work" && pwd)"
[ -z "$(ls -A "$work")" ] || die "workdir $work is not empty"
zip_in="${3:-}"

# 1. the run and its artifact
gh api "repos/$repo/actions/runs/$run" \
  --jq '[.head_sha, .path, .status, .conclusion, .head_repository.full_name, .repository.full_name] | map(tostring) | join(",")' \
  > "$work/run.csv" || die "run $run not found in $repo"
IFS=, read -r head_sha wf_path status conclusion head_repo run_repo < "$work/run.csv"
[ "$wf_path" = ".github/workflows/gds.yaml" ] || die "run $run is not a gds workflow run ($wf_path)"
[ "$status,$conclusion" = "completed,success" ] || die "run $run is $status/$conclusion"
[ "$run_repo" = "$repo" ] && [ "$head_repo" = "$repo" ] || die "run $run is from $head_repo, not $repo"
gh api --paginate "repos/$repo/actions/runs/$run/artifacts?per_page=100" \
  --jq '.artifacts[] | select(.name == "tt_submission") | [.id, (.digest // "none"), .expired] | map(tostring) | join(",")' \
  > "$work/art.csv" || die "cannot list the artifacts of run $run"
[ "$(wc -l < "$work/art.csv")" -eq 1 ] || die "run $run has $(wc -l < "$work/art.csv") tt_submission artifacts"
IFS=, read -r art_id art_digest art_expired < "$work/art.csv"
case "$art_digest" in sha256:????????????????????????????????????????????????????????????????) ;;
  *) die "no SHA-256 digest recorded for the artifact ($art_digest)";; esac
echo "run      $run ($wf_path, $conclusion), head $head_sha"
echo "artifact $art_id, recorded $art_digest"

# 2. the zip
if [ -n "$zip_in" ]; then
  cp "$zip_in" "$work/tt_submission.zip" || die "cannot copy $zip_in"
else
  [ "$art_expired" = "false" ] || die "the artifact has expired: pass a kept copy as the third argument"
  gh api "repos/$repo/actions/artifacts/$art_id/zip" > "$work/tt_submission.zip" || die "download failed"
fi
got="sha256:$(sha256sum < "$work/tt_submission.zip" | cut -c1-64)"
[ "$got" = "$art_digest" ] || die "artifact digest mismatch: got $got, GitHub recorded $art_digest"
echo "artifact digest matches"
mkdir "$work/art" && unzip -q "$work/tt_submission.zip" -d "$work/art" || die "unzip failed"
ts="$work/art/tt_submission"
for f in tt_um_shreyansh_referee.v tt_um_shreyansh_referee.nom.spef tt_um_shreyansh_referee.gds \
         tt_um_shreyansh_referee.lef resolved.json stats/metrics.csv pdk.json commit_id.json; do
  [ -s "$ts/$f" ] || die "the artifact has no tt_submission/$f"
done

# 3. the frozen inputs
np="$root/formal/netlist_eq/provenance.py"
python3 "$np" "$root" "$work/art" --json "$work/provenance.json" > "$work/provenance.txt"
prc=$?
cat "$work/provenance.txt"
[ "$prc" -eq 0 ] || die "the artifact's inputs differ from this checkout's (provenance.py exit $prc)"
out="$(python3 "$np" "$root" "$work/art" --plant src/project.v)"
[ $? -eq 1 ] && printf '%s\n' "$out" | grep -qE "  DIFFERS  src/project.v\$" || die "control: a changed src/project.v was not reported"
out="$(python3 "$np" "$root" "$work/art" --extra src/unexpected.v)"
[ $? -eq 1 ] && printf '%s\n' "$out" | grep -qE "  EXTRA    src/unexpected.v\$" || die "control: an extra file was not reported"
echo "inputs   identical to this checkout; 2 planted differences reported"

# 4. the built commit and its macro files
built="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["commit"])' "$ts/commit_id.json")" \
  || die "cannot read commit_id.json"
case "$built" in [0-9a-f]*) ;; *) die "bad commit in commit_id.json: $built";; esac
git -C "$root" cat-file -e "$built^{commit}" 2> /dev/null || die "the built commit $built is not in this clone (fetch-depth 0?)"
mt_built="$(git -C "$root" rev-parse "$built:macro")" || die "no macro/ at $built"
mt_here="$(git -C "$root" rev-parse "HEAD:macro")" || die "no macro/ here"
[ "$mt_built" = "$mt_here" ] || die "macro/ differs between the built commit ($mt_built) and this checkout ($mt_here)"
[ -z "$(git -C "$root" status --porcelain -- macro)" ] || die "macro/ has local changes"
echo "built    $built; macro/ tree $mt_here (same as this checkout)"

# 5. the pins
read -r flow flow_version pdk pdk_commit < <(python3 -c '
import json, re, sys
d = json.load(open(sys.argv[1]))
f, v, p, c = d.get("FLOW_NAME", ""), d.get("FLOW_VERSION", ""), d.get("PDK", ""), d.get("PDK_VERSION", "")
if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", p) or not re.fullmatch(r"[0-9a-f]{40}", c) or not re.fullmatch(r"[A-Za-z]+", f) \
        or not re.fullmatch(r"[0-9][0-9a-z.]*", v):
    sys.exit("bad pdk.json")
print(f, v, p, c)' "$ts/pdk.json") || die "cannot read pdk.json"
tt_app="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("app", ""))' "$ts/commit_id.json")"
[ -z "${EXPECT_FLOW:-}" ] || [ "$flow $flow_version" = "$EXPECT_FLOW" ] || die "flow is $flow $flow_version, expected $EXPECT_FLOW"
[ -z "${EXPECT_PDK_COMMIT:-}" ] || [ "$pdk_commit" = "$EXPECT_PDK_COMMIT" ] || die "PDK commit $pdk_commit, expected $EXPECT_PDK_COMMIT"
if [ -n "${EXPECT_TT_TOOLS:-}" ]; then
  # commit_id.json's "app" ends with the tooling's short commit: it must be there, and a prefix of the pin
  tt_short="${tt_app##* }"
  [[ "$tt_short" =~ ^[0-9a-f]{7,40}$ ]] || die "no tooling commit in commit_id.json ('$tt_app')"
  case "$EXPECT_TT_TOOLS" in "$tt_short"*) ;; *) die "Tiny Tapeout tooling '$tt_app', expected $EXPECT_TT_TOOLS";; esac
fi
echo "pins     $flow $flow_version, $pdk at $pdk_commit, $tt_app"

# 6. the PDK files
python3 "$here/sta_env.py" pdk-files "$ts/resolved.json" > "$work/pdk-files.txt" || die "sta_env.py pdk-files failed"
while read -r f; do
  case "$f" in "$pdk"/*) ;; *) die "unexpected PDK path $f";; esac
  mkdir -p "$work/pdk/$(dirname "$f")"
  curl -fsSL --retry 3 -o "$work/pdk/$f" "https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/$pdk_commit/$f" \
    || die "cannot fetch $f"
done < "$work/pdk-files.txt"
echo "PDK      $(wc -l < "$work/pdk-files.txt") files fetched at $pdk_commit"

python3 - "$work" "$root" "$repo" "$run" "$head_sha" "$built" "$art_id" "$art_digest" "$flow $flow_version" \
  "$pdk" "$pdk_commit" "$tt_app" "$mt_here" <<'EOF' || die "cannot write inputs.json"
import hashlib, json, os, subprocess, sys
work, root, repo, run, head, built, art, digest, flow, pdk, commit, tt, mtree = sys.argv[1:]
h = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
ts = os.path.join(work, "art", "tt_submission")
files = {f: h(os.path.join(ts, f)) for f in ("tt_um_shreyansh_referee.v", "tt_um_shreyansh_referee.nom.spef",
        "tt_um_shreyansh_referee.gds", "tt_um_shreyansh_referee.lef", "resolved.json", "stats/metrics.csv",
        "pdk.json", "commit_id.json")}
pdkf = {f: h(os.path.join(work, "pdk", f)) for f in open(os.path.join(work, "pdk-files.txt")).read().split()}
mdir = os.path.join(root, "macro")
macro = {os.path.relpath(os.path.join(d, f), root): h(os.path.join(d, f))
         for d, _, fs in os.walk(mdir) for f in sorted(fs)}
checkout = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
dirty = bool(subprocess.run(["git", "-C", root, "status", "--porcelain", "--", "tools/characterize", "macro"],
                            capture_output=True, text=True).stdout.strip())
json.dump({"repository": repo, "run": int(run), "workflow": ".github/workflows/gds.yaml", "run_conclusion": "success",
           "run_head_commit": head, "built_commit": built, "checked_by": {"commit": checkout, "dirty": dirty},
           "artifact": {"id": int(art), "name": "tt_submission", "digest": digest},
           "artifact_files_sha256": files, "flow": flow, "pdk": pdk, "pdk_commit": commit, "tt_tools": tt,
           "pdk_files_sha256": pdkf, "macro_tree": mtree, "macro_files_sha256": macro,
           "provenance": json.load(open(os.path.join(work, "provenance.json")))},
          open(os.path.join(work, "inputs.json"), "w"), indent=2)
EOF
echo "wrote $work/inputs.json"

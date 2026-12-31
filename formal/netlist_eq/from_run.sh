#!/bin/bash
# Run the netlist equivalence check (run.sh) on the netlist of ONE named
# hardening run, so the result is tied to that run's artifact and nothing else:
#
#   formal/netlist_eq/from_run.sh <run_id> [workdir]
#
#   <run_id>   a run of the gds workflow in this repository (it must still have
#              its tt_submission artifact; GitHub keeps artifacts for 90 days)
#   [workdir]  where the files go (default: a new temporary directory, kept)
#
# Steps, each one stops the script on failure:
#   1. find the run's tt_submission artifact and the digest GitHub recorded for it
#   2. download it; its SHA-256 must equal that digest
#   3. its src/*.v must equal this checkout's src/*.v (the proof compares the
#      netlist with this checkout's RTL, so both must be the same design), and
#      every file git tracks under src/, and info.yaml, must be in the artifact
#      with the same bytes (provenance.py); five planted differences (one byte
#      of info.yaml, src/config.json, src/pdn_cfg.tcl, src/project.v, and an
#      unexpected extra file) must each be reported, or the check is broken
#   4. fetch the PDK's standard-cell liberty file at the commit the run names in
#      tt_submission/pdk.json
#   5. run.sh on tt_submission/tt_um_shreyansh_referee.v
# It writes summary.json in the workdir: run, commits, artifact digest, the
# hashes of the netlist, the liberty, the RTL and each input file, the PDK
# commit and the result.
# Needs: gh (authenticated: GH_TOKEN in CI), curl, unzip, python3, sha256sum,
# and run.sh's tools (yosys, yosys-abc).
#
# Exit 0 only if every step passes; run.sh's own exit code otherwise, or 2.
set -u
export LC_ALL=C  # the src/*.v glob order, hence the RTL hash, must not depend on the locale
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
[ $# -ge 1 ] || { sed -n '2,22p' "$0"; exit 2; }
run="$1"
case "$run" in *[!0-9]*|"") echo "from_run.sh: run id must be a number: $run"; exit 2;; esac
for tool in gh curl unzip python3 sha256sum; do
  command -v "$tool" > /dev/null || { echo "from_run.sh: $tool not found"; exit 2; }
done
repo="${GITHUB_REPOSITORY:-JSpectre20/referee}"
die() { echo "from_run.sh: $*"; exit 2; }
work="${2:-$(mktemp -d)}"
[ ! -e "$work" ] || [ -d "$work" ] || die "workdir $work exists and is not a directory"
mkdir -p "$work" || die "cannot create $work"
work="$(cd "$work" && pwd)" || die "cannot enter $work"
[ -n "$work" ] && [ "$work" != "/" ] || die "bad workdir"
[ -z "$(ls -A "$work")" ] || die "workdir $work is not empty (a result left there could be mistaken for this run's)"
echo "work directory: $work"
checker="$(git -C "$root" rev-parse HEAD 2>/dev/null || echo unknown)"
[ -z "$(git -C "$root" status --porcelain -- src info.yaml formal/netlist_eq 2>/dev/null)" ] && dirty=false || dirty=true

# 1. the artifact and its recorded digest (only tt_submission: never the large log artifacts)
# the run must be a successful run of this repository's gds workflow
gh api "repos/$repo/actions/runs/$run" \
  --jq '[.head_sha, .path, .status, .conclusion, .head_repository.full_name, .repository.full_name] | map(tostring) | join(",")' \
  > "$work/run.csv" || die "run $run not found in $repo"
IFS=, read -r head_sha wf_path status conclusion head_repo run_repo < "$work/run.csv"
[ "$wf_path" = ".github/workflows/gds.yaml" ] || die "run $run is not a gds workflow run ($wf_path)"
[ "$status,$conclusion" = "completed,success" ] || die "run $run is $status/$conclusion, not completed/success"
[ "$run_repo" = "$repo" ] && [ "$head_repo" = "$repo" ] || die "run $run is from $head_repo, not $repo"
gh api --paginate "repos/$repo/actions/runs/$run/artifacts?per_page=100" \
  --jq '.artifacts[] | select(.name == "tt_submission") | [.id, (.digest // "none"), .expired] | map(tostring) | join(",")' > "$work/art.csv" \
  || die "cannot list the artifacts of run $run"
[ "$(wc -l < "$work/art.csv")" -eq 1 ] || die "run $run has $(wc -l < "$work/art.csv") tt_submission artifacts (need exactly 1)"
IFS=, read -r art_id art_digest art_expired < "$work/art.csv"
[ "$art_expired" = "false" ] || die "run $run: the tt_submission artifact has expired"
case "$art_digest" in sha256:????????????????????????????????????????????????????????????????) ;;
  *) die "run $run: no SHA-256 digest recorded for the artifact ($art_digest)";; esac
echo "run      $run ($wf_path, $conclusion), commit $head_sha"
echo "artifact $art_id, recorded $art_digest"

# 2. download and check the digest
gh api "repos/$repo/actions/artifacts/$art_id/zip" > "$work/tt_submission.zip" || die "download failed"
got="sha256:$(sha256sum < "$work/tt_submission.zip" | cut -c1-64)"
[ "$got" = "$art_digest" ] || die "artifact digest mismatch: got $got, GitHub recorded $art_digest"
echo "artifact digest matches"
mkdir "$work/art" || die "cannot create $work/art"
unzip -q "$work/tt_submission.zip" -d "$work/art" || die "unzip failed"
net="$work/art/tt_submission/tt_um_shreyansh_referee.v"
[ -s "$net" ] || die "no tt_submission/tt_um_shreyansh_referee.v in the artifact"

# 3. the artifact's RTL is this checkout's RTL
rtl_here="$(cat "$root"/src/*.v | sha256sum | cut -c1-64)"
rtl_art="$(cat "$work"/art/src/*.v | sha256sum | cut -c1-64)"
[ "$rtl_here" = "$rtl_art" ] || die "the run built different RTL (src/*.v $rtl_art) from this checkout's ($rtl_here)"
echo "RTL      $rtl_here  (artifact == checkout)"
python3 "$here/provenance.py" "$root" "$work/art" --json "$work/provenance.json" > "$work/provenance.txt"
prc=$?
cat "$work/provenance.txt"
[ "$prc" -eq 0 ] || die "the artifact's inputs differ from this checkout's (provenance.py exit $prc)"
for f in info.yaml src/config.json src/pdn_cfg.tcl src/project.v; do
  out="$(python3 "$here/provenance.py" "$root" "$work/art" --plant "$f")"
  crc=$?
  [ "$crc" -eq 1 ] && printf '%s\n' "$out" | grep -qE "  DIFFERS  $f\$" \
    && [ "$(printf '%s\n' "$out" | tail -1 | sed 's/.*, //')" = "1 problems" ] \
    || { printf '%s\n' "$out"; die "control: a changed $f was not reported (the provenance check is broken)"; }
done
out="$(python3 "$here/provenance.py" "$root" "$work/art" --extra src/unexpected.v)"
crc=$?
[ "$crc" -eq 1 ] && printf '%s\n' "$out" | grep -qE "  EXTRA    src/unexpected.v\$" \
  && [ "$(printf '%s\n' "$out" | tail -1 | sed 's/.*, //')" = "1 problems" ] \
  || { printf '%s\n' "$out"; die "control: an extra file was not reported (the provenance check is broken)"; }
echo "inputs   every tracked src/ file and info.yaml identical; 5 planted differences reported"

# 4. the liberty file at the run's PDK commit
read -r pdk pdk_commit < <(python3 -c '
import json, re, sys
d = json.load(open(sys.argv[1]))
p, c = d.get("PDK", ""), d.get("PDK_VERSION", "")
if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", p) or not re.fullmatch(r"[0-9a-f]{40}", c):
    sys.exit("bad pdk.json")
print(p, c)' "$work/art/tt_submission/pdk.json") || die "cannot read tt_submission/pdk.json"
lib="$work/${pdk#ihp-}_stdcell_typ_1p20V_25C.lib"
url="https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/$pdk_commit/$pdk/libs.ref/${pdk#ihp-}_stdcell/lib/$(basename "$lib")"
curl -fsSL --retry 3 -o "$lib" "$url" || die "cannot fetch $url"
echo "PDK      $pdk at $pdk_commit"
built="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["commit"])' "$work/art/tt_submission/commit_id.json" 2>/dev/null)" \
  || die "cannot read tt_submission/commit_id.json"
echo "built    $built (the commit the hardening flow checked out)"

# 5. the proof and its controls
set -o pipefail
"$here/run.sh" "$net" "$lib" "$work/eq" 2>&1 | tee "$work/run.log"
rc=$?
set +o pipefail

python3 - "$work" "$repo" "$run" "$wf_path" "$head_sha" "$built" "$checker" "$dirty" "$(yosys -V)" "$art_id" "$art_digest" "$pdk" "$pdk_commit" "$rtl_here" "$rc" <<'EOF'
import hashlib, json, sys
work, repo, run, wf, sha, built, checker, dirty, yosys, art, digest, pdk, commit, rtl, rc = sys.argv[1:]
h = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
lib = f"{work}/{pdk.removeprefix('ihp-')}_stdcell_typ_1p20V_25C.lib"
json.dump({"repository": repo, "run": int(run), "workflow": wf, "run_conclusion": "success",
           "checked_by": {"commit": checker, "dirty": dirty == "true", "yosys": yosys}, "run_head_commit": sha, "built_commit": built,
           "artifact": {"id": int(art), "name": "tt_submission", "digest": digest},
           "netlist_sha256": h(f"{work}/art/tt_submission/tt_um_shreyansh_referee.v"),
           "liberty_sha256": h(lib), "pdk": pdk, "pdk_commit": commit,
           "rtl_sha256": rtl,
           **{k + "_sha256": v for k, v in json.load(open(f"{work}/provenance.json")).items()}, "run_sh_exit": int(rc), "result": "pass" if rc == "0" else "fail"},
          open(f"{work}/summary.json", "w"), indent=2)
EOF
[ $? -eq 0 ] || die "cannot write summary.json"
cat "$work/summary.json"
exit "$rc"

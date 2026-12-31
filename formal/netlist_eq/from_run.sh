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
#      netlist with this checkout's RTL, so both must be the same design)
#   4. fetch the PDK's standard-cell liberty file at the commit the run names in
#      tt_submission/pdk.json
#   5. run.sh on tt_submission/tt_um_shreyansh_referee.v
# It writes summary.json in the workdir: run, commits, artifact digest, the
# hashes of the netlist, the liberty and the RTL, the PDK commit and the result.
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
work="${2:-$(mktemp -d)}"
mkdir -p "$work"
work="$(cd "$work" && pwd)"
echo "work directory: $work"
die() { echo "from_run.sh: $*"; exit 2; }

# 1. the artifact and its recorded digest (only tt_submission: never the large log artifacts)
gh api "repos/$repo/actions/runs/$run" --jq '[.head_sha, .name, .conclusion] | @tsv' > "$work/run.tsv" \
  || die "run $run not found in $repo"
read -r head_sha wf_name conclusion < "$work/run.tsv"
gh api --paginate "repos/$repo/actions/runs/$run/artifacts?per_page=100" \
  --jq '.artifacts[] | select(.name == "tt_submission") | [.id, .digest, .expired] | @tsv' > "$work/art.tsv" \
  || die "cannot list the artifacts of run $run"
[ "$(wc -l < "$work/art.tsv")" -eq 1 ] || die "run $run has $(wc -l < "$work/art.tsv") tt_submission artifacts (need exactly 1)"
read -r art_id art_digest art_expired < "$work/art.tsv"
[ "$art_expired" = "false" ] || die "run $run: the tt_submission artifact has expired"
case "$art_digest" in sha256:????????????????????????????????????????????????????????????????) ;;
  *) die "run $run: no SHA-256 digest recorded for the artifact ($art_digest)";; esac
echo "run      $run ($wf_name, $conclusion), commit $head_sha"
echo "artifact $art_id, recorded $art_digest"

# 2. download and check the digest
gh api "repos/$repo/actions/artifacts/$art_id/zip" > "$work/tt_submission.zip" || die "download failed"
got="sha256:$(sha256sum < "$work/tt_submission.zip" | cut -c1-64)"
[ "$got" = "$art_digest" ] || die "artifact digest mismatch: got $got, GitHub recorded $art_digest"
echo "artifact digest matches"
rm -rf "$work/art"
mkdir "$work/art"
unzip -q "$work/tt_submission.zip" -d "$work/art" || die "unzip failed"
net="$work/art/tt_submission/tt_um_shreyansh_referee.v"
[ -s "$net" ] || die "no tt_submission/tt_um_shreyansh_referee.v in the artifact"

# 3. the artifact's RTL is this checkout's RTL
rtl_here="$(cat "$root"/src/*.v | sha256sum | cut -c1-64)"
rtl_art="$(cat "$work"/art/src/*.v | sha256sum | cut -c1-64)"
[ "$rtl_here" = "$rtl_art" ] || die "the run built different RTL (src/*.v $rtl_art) from this checkout's ($rtl_here)"
echo "RTL      $rtl_here  (artifact == checkout)"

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

python3 - "$work" "$repo" "$run" "$head_sha" "$built" "$art_id" "$art_digest" "$pdk" "$pdk_commit" "$rtl_here" "$rc" <<'EOF'
import hashlib, json, sys
work, repo, run, sha, built, art, digest, pdk, commit, rtl, rc = sys.argv[1:]
h = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
lib = f"{work}/{pdk.removeprefix('ihp-')}_stdcell_typ_1p20V_25C.lib"
json.dump({"repository": repo, "run": int(run), "run_head_commit": sha, "built_commit": built,
           "artifact": {"id": int(art), "name": "tt_submission", "digest": digest},
           "netlist_sha256": h(f"{work}/art/tt_submission/tt_um_shreyansh_referee.v"),
           "liberty_sha256": h(lib), "pdk": pdk, "pdk_commit": commit,
           "rtl_sha256": rtl, "run_sh_exit": int(rc), "result": "pass" if rc == "0" else "fail"},
          open(f"{work}/summary.json", "w"), indent=2)
EOF
cat "$work/summary.json"
exit "$rc"

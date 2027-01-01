#!/bin/bash
# Pull the pinned LibreLane container, record the tool versions, and take out of it
# the SDC the run used (LibreLane's scripts/base.sdc), checked against the LibreLane
# tag. Used by the sta and power jobs of characterize.yaml.
#
#   tools/characterize/container_setup.sh <workdir>
#
# Environment: LIBRELANE_IMAGE (name@digest), LIBRELANE_COMMIT (the tag's commit).
# <workdir>/in is fetch_run.sh's output. Writes <workdir>/versions.txt,
# <workdir>/image.txt and <workdir>/base.sdc. Exit 0, or 1 on any failure.
set -euo pipefail
W="$1"
: "${LIBRELANE_IMAGE:?}" "${LIBRELANE_COMMIT:?}"
docker pull "$LIBRELANE_IMAGE"
docker image inspect --format '{{json .RepoDigests}}' "$LIBRELANE_IMAGE" | tee "$W/image.txt"
{
  echo "image $LIBRELANE_IMAGE"
  docker run --rm "$LIBRELANE_IMAGE" sta -version | sed 's/^/OpenSTA /'
  docker run --rm "$LIBRELANE_IMAGE" openroad -version | sed 's/^/OpenROAD /'
  docker run --rm "$LIBRELANE_IMAGE" python3 -c 'import librelane; print("librelane", librelane.__version__)'
  echo "SPEF written by $(grep -m1 '^\*VERSION' "$W/in/art/tt_submission/tt_um_shreyansh_referee.nom.spef")"
} | tee "$W/versions.txt"
# the run's FALLBACK_SDC path inside the image: present means the same Nix store build of LibreLane
fb="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["FALLBACK_SDC"])' "$W/in/art/tt_submission/resolved.json")"
if docker run --rm "$LIBRELANE_IMAGE" cat "$fb" > "$W/base.sdc" 2> /dev/null; then
  echo "flow SDC: the run's own store path $fb is in the image (same Nix build)" | tee -a "$W/versions.txt"
else
  echo "flow SDC: the run's store path $fb is NOT in the image; using the image's librelane/scripts/base.sdc" \
    | tee -a "$W/versions.txt"
  docker run --rm "$LIBRELANE_IMAGE" python3 -c \
    'import librelane, os; print(open(os.path.join(os.path.dirname(librelane.__file__), "scripts", "base.sdc")).read(), end="")' \
    > "$W/base.sdc"
fi
curl -fsSL "https://raw.githubusercontent.com/librelane/librelane/$LIBRELANE_COMMIT/librelane/scripts/base.sdc" -o "$W/base.sdc.tag"
if cmp -s "$W/base.sdc" "$W/base.sdc.tag"; then
  echo "base.sdc $(sha256sum < "$W/base.sdc" | cut -c1-64), identical to LibreLane tag 3.1.0 ($LIBRELANE_COMMIT)" \
    | tee -a "$W/versions.txt"
else
  echo "base.sdc DIFFERS from LibreLane tag 3.1.0 ($LIBRELANE_COMMIT)" | tee -a "$W/versions.txt"
  exit 1
fi

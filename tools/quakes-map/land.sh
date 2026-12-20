#!/bin/sh
# Draws services/app/src/quakes/land.svg, quake watch's land (ADR 0024), from
# Natural Earth's 1:110m land (public domain), in Docker. The packages are
# installed in the container alone, at exact versions: world-atlas 2.0.2
# (Natural Earth's land as TopoJSON), topojson-client 3.1.0 and d3-geo 3.1.1,
# in the app's own Node image, pinned by digest. Run again only to change the
# map; the file is committed, and git diff shows what changed.
#   tools/quakes-map/land.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$(cd "$here/../../services/app/src/quakes" && pwd)
# As whoever owns the caller's files, so the file written stays theirs: under
# rootless Docker that is container root, which maps to the caller
# (tools/release/cosign.sh).
if docker info -f '{{println .SecurityOptions}}' 2>/dev/null | grep -q rootless; then
  as_caller="0:0"
else
  as_caller="$(id -u):$(id -g)"
fi
docker run --rm -v "$here:/tool:ro" -v "$out:/out" -u "$as_caller" -e HOME=/tmp \
  node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 \
  sh -c 'mkdir -p /tmp/w && cd /tmp/w \
    && npm install --no-save --no-package-lock --ignore-scripts --no-audit --no-fund --loglevel=error \
         world-atlas@2.0.2 topojson-client@3.1.0 d3-geo@3.1.1 \
    && cp /tool/land.mjs . && node land.mjs /out/land.svg'

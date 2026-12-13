#!/bin/sh
# Bouwt en publiceert de ModLab-AI-worker op GHCR met een vaste versie (nooit 'latest').
#   GHCR_TOKEN=<PAT met write:packages> ./publish.sh 1.0.0
# Draai dit op een machine met Docker en internet (geen GPU nodig om te bouwen). De lopende worker wordt niet geraakt.
set -eu
VERSION="${1:?gebruik: ./publish.sh <versie>, bv. 1.0.0}"
OWNER="${GHCR_OWNER:-jonasz1996}"
IMAGE="ghcr.io/${OWNER}/modlab-ai-worker:${VERSION}"
case "$VERSION" in latest|"") echo "geef een vaste versie, geen latest" >&2; exit 1;; esac
cd "$(dirname "$0")"
docker build --build-arg VERSION="$VERSION" -t "$IMAGE" .
if [ -n "${GHCR_TOKEN:-}" ]; then
  printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "$OWNER" --password-stdin
fi
docker push "$IMAGE"
docker image inspect "$IMAGE" --format 'gepubliceerd: {{index .RepoDigests 0}}'

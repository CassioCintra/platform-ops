#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

version() {
    commit=$(git -C "$1" rev-parse --short HEAD)
    [ -z "$(git -C "$1" status --porcelain)" ] && echo "$commit" || echo "$commit-dirty-$(date +%s)"
}

images=""
for repository in ${*:-$REPOSITORIES}; do
    tag="$repository:$(version "$ROOT/../$repository")"
    docker build -t "localhost:5000/$tag" "$ROOT/../$repository"
    docker push "localhost:5000/$tag"
    images="$images switchboard-registry:5000/$tag"
done

create_secrets "$NAMESPACE"
apply_manifests "$ENVIRONMENT" "$NAMESPACE" "$images $(running_images "$NAMESPACE")"

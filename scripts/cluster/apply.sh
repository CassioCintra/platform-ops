#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
branch=$([ "$ENVIRONMENT" = prod ] && echo main || echo development)
for repository in $REPOSITORIES; do
    git -C "$ROOT/../$repository" fetch -q origin "$branch"
done
VARIABLES_REF=origin/$branch
apply_manifests "$ENVIRONMENT" "$NAMESPACE" "$(running_images "$NAMESPACE")"

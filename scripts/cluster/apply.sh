#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
for repository in $REPOSITORIES; do
    git -C "$ROOT/../$repository" fetch -q origin main
done
VARIABLES_REF=origin/main
apply_manifests prod "$NAMESPACE" "$(running_images "$NAMESPACE")"

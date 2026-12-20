#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
apply_manifests "$ENVIRONMENT" "$NAMESPACE" "$(running_images "$NAMESPACE")"

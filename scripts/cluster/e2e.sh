#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
SOURCE_NAMESPACE=$NAMESPACE
NAMESPACE=switchboard-e2e

kube delete namespace "$NAMESPACE" "$NAMESPACE-infra" --ignore-not-found
create_secrets "$NAMESPACE"
apply_manifests e2e "$NAMESPACE" "$* $(running_images "$SOURCE_NAMESPACE")"

E2E_NAMESPACE=$NAMESPACE PYTHONDONTWRITEBYTECODE=1 python3 "$ROOT/scripts/e2e/flow.py"

[ -n "${KEEP:-}" ] || kube delete namespace "$NAMESPACE" "$NAMESPACE-infra"

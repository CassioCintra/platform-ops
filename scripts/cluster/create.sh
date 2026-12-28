#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

k3d cluster create --config "$ROOT/k8s/cluster.yaml"
# ENVIRONMENT=dev "$ROOT/scripts/cluster/deploy.sh"
ENVIRONMENT=prod "$ROOT/scripts/cluster/deploy.sh"

#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

k3d cluster create --config "$ROOT/k8s/cluster.yaml"
"$ROOT/scripts/cluster/deploy.sh"

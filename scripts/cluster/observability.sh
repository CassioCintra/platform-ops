#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

create_namespace observability
if ! kube -n observability get secret grafana >/dev/null 2>&1; then
    echo "ADMIN_PASSWORD=$(openssl rand -hex 24)" | kube -n observability create secret generic grafana --from-env-file=/dev/stdin
fi

kubectl kustomize "$ROOT/k8s/observability" | kube apply -f -
for workload in statefulset/loki deployment/alloy deployment/grafana; do
    kube -n observability rollout status "$workload" --timeout=300s
done

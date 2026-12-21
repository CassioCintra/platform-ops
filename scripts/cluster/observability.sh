#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

create_namespace observability
if ! kube -n observability get secret grafana >/dev/null 2>&1; then
    echo "ADMIN_PASSWORD=$(openssl rand -hex 24)" | kube -n observability create secret generic grafana --from-env-file=/dev/stdin
fi
if ! kube -n observability get secret grafana-alerts >/dev/null 2>&1; then
    kube -n observability create secret generic grafana-alerts --from-literal=ALERT_EMAIL=alertas@switchboard.invalid
fi

kubectl kustomize "$ROOT/k8s/observability" | kube apply -f -
for workload in statefulset/loki statefulset/prometheus statefulset/tempo deployment/kube-state-metrics deployment/alloy deployment/grafana; do
    kube -n observability rollout status "$workload" --timeout=300s
done

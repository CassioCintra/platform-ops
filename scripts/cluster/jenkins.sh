#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

tag="jenkins:$(cat "$ROOT"/docker/jenkins/* | sha256sum | cut -c1-12)"
docker build -t "localhost:5000/$tag" "$ROOT/docker/jenkins"
docker push "localhost:5000/$tag"

kube create namespace jenkins --dry-run=client -o yaml | kube apply -f - >/dev/null
if ! kube -n jenkins get secret jenkins >/dev/null 2>&1; then
    echo "ADMIN_PASSWORD=$(openssl rand -hex 24)" | kube -n jenkins create secret generic jenkins --from-env-file=/dev/stdin
fi
if ! kube -n jenkins get secret ai-triage-postgres >/dev/null 2>&1; then
    echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" \
        | kube -n jenkins create secret generic ai-triage-postgres --from-env-file=/dev/stdin
fi

triage=$(kube -n jenkins get deployment ai-triage -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true)
if [ -z "$triage" ]; then
    triage="ai-triage:$(git -C "$ROOT/../ai-triage" rev-parse --short HEAD)"
    docker build -t "localhost:5000/$triage" "$ROOT/../ai-triage"
    docker push "localhost:5000/$triage"
    triage="switchboard-registry:5000/$triage"
fi

kubectl kustomize "$ROOT/k8s/jenkins" | sed "s#jenkins:unset#$tag#; s#ai-triage:unset#$triage#" | kube apply -f -
kube -n jenkins rollout status statefulset/jenkins --timeout=600s
kube -n jenkins rollout status statefulset/ai-triage-postgres --timeout=300s
kube -n jenkins rollout status deployment/ai-triage --timeout=300s

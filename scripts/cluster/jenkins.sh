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

kubectl kustomize "$ROOT/k8s/jenkins" | sed "s#jenkins:unset#$tag#" | kube apply -f -
kube -n jenkins rollout status statefulset/jenkins --timeout=600s

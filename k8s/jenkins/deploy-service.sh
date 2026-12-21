#!/bin/sh
set -eu
namespace=$1 deployment=$2 service=$3 image=$4 environment=$5

running=$(kubectl -n "$namespace" get deployment "$deployment" \
    -o jsonpath='{.spec.template.spec.containers[0].image} {.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')

if [ -d k8s ]; then
    files=""
    for name in common "$environment"; do
        [ ! -f "k8s/$name.env" ] || files="$files k8s/$name.env"
    done
    digest=$(cat $files </dev/null | sha256sum | cut -c1-8)
    variables="$service-${image##*:}-$digest"
    if [ "$running" = "$image $variables" ]; then
        echo "${image##*:} · variáveis $digest · nada mudou" > deploy-result.txt
        echo "Já está rodando $image com as variáveis $variables. Nada a fazer."
        exit 0
    fi
    if ! kubectl -n "$namespace" get configmap "$variables" >/dev/null 2>&1; then
        set --
        for file in $files; do set -- "$@" --from-env-file="$file"; done
        kubectl -n "$namespace" create configmap "$variables" "$@"
    fi
    kubectl -n "$namespace" patch deployment "$deployment" -p "{\"spec\": {\"template\": {\"spec\": {\"containers\": [
        {\"name\": \"app\", \"image\": \"$image\", \"envFrom\": [{\"configMapRef\": {\"name\": \"$variables\"}}]}
    ]}}}}"
    result="${image##*:} · variáveis $digest"
else
    if [ "${running% *}" = "$image" ]; then
        echo "${image##*:} · nada mudou" > deploy-result.txt
        echo "Já está rodando $image. Nada a fazer."
        exit 0
    fi
    kubectl -n "$namespace" set image "deployment/$deployment" "app=$image"
    result="${image##*:}"
fi

if ! kubectl -n "$namespace" rollout status "deployment/$deployment" --timeout=300s; then
    kubectl -n "$namespace" rollout undo "deployment/$deployment"
    kubectl -n "$namespace" rollout status "deployment/$deployment" --timeout=300s
    exit 1
fi
echo "$result" > deploy-result.txt

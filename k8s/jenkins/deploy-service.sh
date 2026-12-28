#!/bin/sh
set -eu
namespace=$1 deployment=$2 service=$3 image=$4
triage_url=http://ai-triage.jenkins:8086/triage/v1/rollbacks

read_cluster() { timeout 15 kubectl -n "$namespace" "$@" 2>&1 || true; }

failed_rollout_evidence() {
    revision=$(read_cluster get deployment "$deployment" \
        -o jsonpath='{.metadata.annotations.deployment\.kubernetes\.io/revision}')
    hash=$(read_cluster get replicasets -l "app=$deployment" \
        -o jsonpath='{range .items[*]}{.metadata.annotations.deployment\.kubernetes\.io/revision} {.metadata.labels.pod-template-hash}{"\n"}{end}' \
        | awk -v revision="$revision" '$1 == revision { print $2 }')
    failed="app=$deployment,pod-template-hash=${hash:-unknown}"
    pod=$(read_cluster get pods -l "$failed" -o jsonpath='{.items[*].metadata.name}' | cut -d' ' -f1)

    echo "=== replicaset ==="
    read_cluster describe replicasets -l "$failed" | tail -c 20000
    echo "=== pod ==="
    read_cluster describe pods -l "$failed" | tail -c 50000
    [ -n "$pod" ] || return 0
    echo "=== log do container anterior ==="
    read_cluster logs "$pod" -c app --previous --tail=300 | tail -c 50000
    echo "=== log do container atual ==="
    read_cluster logs "$pod" -c app --tail=300 | tail -c 50000
}

triage() { # triage <arquivo com as evidências>
    if curl -sSf --max-time 20 -o rollback-triage.json -H 'Content-Type: text/plain; charset=utf-8' --data-binary "@$1" \
        --url-query "service=$service" --url-query "version=${image##*:}" \
        ${BUILD_URL:+--url-query "buildUrl=$BUILD_URL"} "$triage_url"; then
        sed -n 's/.*"causaProvavel":"\([^"]*\)".*/Causa provável: \1. Detalhes em rollback-triage.json./p' rollback-triage.json
    else
        rm -f rollback-triage.json
        echo "A triagem não respondeu; este rollback ficou sem diagnóstico." >&2
    fi
}

running=$(kubectl -n "$namespace" get deployment "$deployment" \
    -o jsonpath='{.spec.template.spec.containers[0].image} {.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')

if [ -d k8s ]; then
    files=""
    for name in common prod; do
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
    evidence=$(mktemp)
    trap 'rm -f "$evidence"' EXIT
    failed_rollout_evidence > "$evidence" || true
    { kubectl -n "$namespace" rollout undo "deployment/$deployment" \
        && kubectl -n "$namespace" rollout status "deployment/$deployment" --timeout=300s; } \
        || echo "O rollback do $deployment falhou; confira o Deployment." >&2
    triage "$evidence"
    exit 1
fi
echo "$result" > deploy-result.txt

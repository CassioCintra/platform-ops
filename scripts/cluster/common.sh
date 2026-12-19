ROOT=$(cd "$(dirname "$0")/../.." && pwd)
CLUSTER=switchboard
REPOSITORIES="ms-auth ms-workspace-management ms-feature-flags-management ms-audit api-gateway"

kube() { kubectl --context "k3d-$CLUSTER" "$@"; }

running_images() {
    kube -n switchboard get deployments -l component=microservice \
        -o jsonpath='{range .items[*]}{.spec.template.spec.containers[0].image}{"\n"}{end}'
}

create_secrets() { # create_secrets <namespace>
    kube create namespace "$1" --dry-run=client -o yaml | kube apply -f - >/dev/null
    if ! kube -n "$1" get secret switchboard >/dev/null 2>&1; then
        for name in POSTGRES_PASSWORD CONSUL_MANAGEMENT_TOKEN ORDER_SERVICE_CLIENT_SECRET \
            MS_WORKSPACE_MANAGEMENT_CLIENT_SECRET MS_DASHBOARD_CLIENT_SECRET \
            MS_FEATURE_FLAGS_MANAGEMENT_CLIENT_SECRET BFF_DASHBOARD_CLIENT_SECRET; do
            echo "$name=$(openssl rand -hex 24)"
        done | kube -n "$1" create secret generic switchboard --from-env-file=/dev/stdin
    fi
    if ! kube -n "$1" get secret ms-auth-signing-key >/dev/null 2>&1; then
        openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
            | kube -n "$1" create secret generic ms-auth-signing-key --from-file=key.pem=/dev/stdin
    fi
}

apply_manifests() { # apply_manifests <overlay> <namespace> <images>
    manifests=$(kubectl kustomize --load-restrictor LoadRestrictionsNone "$ROOT/k8s/overlays/$1")
    for image in $3; do
        manifests=$(echo "$manifests" | sed "s#${image%:*}:unset#$image#")
    done
    if echo "$manifests" | grep ':unset'; then
        echo "Há serviços sem imagem. Rode deploy.sh sem argumentos." >&2
        return 1
    fi
    kube -n "$2" delete job consul-setup --ignore-not-found >/dev/null
    echo "$manifests" | kube apply -f -
    kube -n "$2" wait --for=condition=complete job/consul-setup --timeout=300s
    for workload in $(kube -n "$2" get statefulsets,deployments -o name); do
        kube -n "$2" rollout status "$workload" --timeout=300s
    done
}

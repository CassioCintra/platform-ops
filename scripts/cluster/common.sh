ROOT=$(cd "$(dirname "$0")/../.." && pwd)
CLUSTER=switchboard
REPOSITORIES="ms-auth ms-workspace-management ms-feature-flags-management ms-audit api-gateway bff-dashboard"
ENVIRONMENT=${ENVIRONMENT:-dev}
case "$ENVIRONMENT" in
    dev) NAMESPACE=switchboard-dev GATEWAY_PORT=8092 BFF_PORT=8095 ;;
    prod) NAMESPACE=switchboard GATEWAY_PORT=8090 BFF_PORT=8093 ;;
    *) echo "Ambiente inválido: $ENVIRONMENT. Use dev ou prod." >&2; exit 1 ;;
esac

kube() { kubectl --context "k3d-$CLUSTER" "$@"; }

running_images() { # running_images <namespace>
    kube -n "$1" get deployments -l component=microservice \
        -o jsonpath='{range .items[*]}{.spec.template.spec.containers[0].image}{"\n"}{end}'
}

create_namespace() { kube create namespace "$1" --dry-run=client -o yaml | kube apply -f - >/dev/null; }

secret_value() { kube -n "$1" get secret switchboard -o jsonpath="{.data.$2}" | base64 -d; }

create_secrets() { # create_secrets <namespace>
    create_namespace "$1"
    create_namespace "$1-infra"
    if ! kube -n "$1-infra" get secret switchboard >/dev/null 2>&1; then
        for name in POSTGRES_PASSWORD CONSUL_MANAGEMENT_TOKEN; do
            echo "$name=$(openssl rand -hex 24)"
        done | kube -n "$1-infra" create secret generic switchboard --from-env-file=/dev/stdin
    fi
    if ! kube -n "$1" get secret switchboard >/dev/null 2>&1; then
        {
            echo "POSTGRES_PASSWORD=$(secret_value "$1-infra" POSTGRES_PASSWORD)"
            for name in ORDER_SERVICE_CLIENT_SECRET MS_WORKSPACE_MANAGEMENT_CLIENT_SECRET \
                MS_DASHBOARD_CLIENT_SECRET MS_FEATURE_FLAGS_MANAGEMENT_CLIENT_SECRET BFF_DASHBOARD_CLIENT_SECRET; do
                echo "$name=$(openssl rand -hex 24)"
            done
        } | kube -n "$1" create secret generic switchboard --from-env-file=/dev/stdin
    fi
    if ! kube -n "$1" get secret ms-auth-signing-key >/dev/null 2>&1; then
        openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
            | kube -n "$1" create secret generic ms-auth-signing-key --from-file=key.pem=/dev/stdin
    fi
    if ! kube -n "$1" get secret bff-dashboard >/dev/null 2>&1; then
        echo "SESSION_SECRET=$(openssl rand -base64 32)" \
            | kube -n "$1" create secret generic bff-dashboard --from-env-file=/dev/stdin
    fi
}

create_variables() { # create_variables <namespace> <ambiente> <serviço> <nome>
    kube -n "$1" get configmap "$4" >/dev/null 2>&1 && return
    directory="$ROOT/../$3/k8s"
    if [ -f "$directory/$2.env" ]; then
        kube -n "$1" create configmap "$4" --from-env-file="$directory/common.env" --from-env-file="$directory/$2.env"
    else
        kube -n "$1" create configmap "$4" --from-env-file="$directory/common.env"
    fi
}

apply_manifests() { # apply_manifests <overlay> <namespace> <images>
    manifests=$(kubectl kustomize --load-restrictor LoadRestrictionsNone "$ROOT/k8s/overlays/$1")
    for image in $3; do
        service=$(basename "${image%:*}")
        variables="$service-${image##*:}"
        if echo "$manifests" | grep -q "name: $service-unset"; then
            create_variables "$2" "$1" "$service" "$variables"
        fi
        manifests=$(echo "$manifests" | sed "s#[^ ]*/$service:unset#$image#; s#name: $service-unset#name: $variables#")
    done
    if echo "$manifests" | grep '[:-]unset'; then
        echo "Há serviços sem imagem. Rode deploy.sh sem argumentos." >&2
        return 1
    fi
    kube -n "$2-infra" delete job consul-setup --ignore-not-found >/dev/null
    echo "$manifests" | kube apply -f -
    kube -n "$2-infra" wait --for=condition=complete job/consul-setup --timeout=300s
    for namespace in "$2-infra" "$2"; do
        for workload in $(kube -n "$namespace" get statefulsets,deployments -o name); do
            kube -n "$namespace" rollout status "$workload" --timeout=300s
        done
    done
}

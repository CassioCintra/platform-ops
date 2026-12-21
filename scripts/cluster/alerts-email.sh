#!/bin/sh
# Avisos do Grafana por e-mail: alerts-email.sh <endereço que recebe os avisos>
set -eu
. "$(dirname "$0")/common.sh"
ADDRESS=${1:?Informe o e-mail que recebe os avisos}

key=$(kube -n "$NAMESPACE" get secret switchboard -o jsonpath='{.data.EMAIL_API_KEY}')
[ -n "$key" ] || { echo "Sem EMAIL_API_KEY no Secret switchboard; rode email-key.sh antes." >&2; exit 1; }
address=$(printf '%s' "$ADDRESS" | base64 | tr -d '\n')
printf '{"apiVersion":"v1","kind":"Secret","metadata":{"name":"grafana-alerts","namespace":"observability"},"data":{"EMAIL_API_KEY":"%s","ALERT_EMAIL":"%s"}}' "$key" "$address" \
    | kube apply -f - >/dev/null
kube -n observability rollout restart deployment/grafana
kube -n observability rollout status deployment/grafana --timeout=300s
echo "Avisos do Grafana vão para o endereço informado."

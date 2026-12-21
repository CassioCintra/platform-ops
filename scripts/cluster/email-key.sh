#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
[ -t 0 ] || { echo "Rode este script direto no terminal." >&2; exit 1; }

trap 'stty echo' EXIT
trap 'exit 1' INT TERM
printf 'Chave de API do Resend (%s): ' "$ENVIRONMENT" >&2
stty -echo
read -r key
stty echo
echo >&2
[ -n "$key" ] || { echo "Nada foi digitado. Cancelado." >&2; exit 1; }

encoded=$(printf '%s' "$key" | base64 | tr -d '\n')
printf '{"data":{"EMAIL_API_KEY":"%s"}}' "$encoded" \
    | kube -n "$NAMESPACE" patch secret switchboard --type merge --patch-file /dev/stdin >/dev/null
kube -n "$NAMESPACE" rollout restart deployment/ms-workspace-management
kube -n "$NAMESPACE" rollout status deployment/ms-workspace-management --timeout=300s
echo "Chave gravada no Secret switchboard, no namespace $NAMESPACE."

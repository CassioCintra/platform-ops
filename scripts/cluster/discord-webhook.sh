#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
[ -t 0 ] || { echo "Rode este script direto no terminal." >&2; exit 1; }

trap 'stty echo' EXIT
trap 'exit 1' INT TERM
printf 'URL do webhook do Discord: ' >&2
stty -echo
read -r url
stty echo
echo >&2
case "$url" in
    https://discord.com/api/webhooks/*) ;;
    *) echo "Não é uma URL de webhook do Discord. Nada foi gravado." >&2; exit 1 ;;
esac
printf 'url = "%s"\n' "$url" | curl -sf --max-time 10 -o /dev/null -K - \
    || { echo "O Discord recusou o webhook. Nada foi gravado." >&2; exit 1; }

printf 'DISCORD_WEBHOOK_URL=%s\n' "$url" \
    | kube -n jenkins create secret generic ai-triage --from-env-file=/dev/stdin --dry-run=client -o yaml \
    | kube apply --server-side --force-conflicts -f - >/dev/null
echo "Webhook gravado no Secret ai-triage, no namespace jenkins."
if kube -n jenkins get deployment ai-triage >/dev/null 2>&1; then
    kube -n jenkins rollout restart deployment/ai-triage
    kube -n jenkins rollout status deployment/ai-triage --timeout=300s
fi

#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
[ -t 0 ] || { echo "Rode este script direto no terminal." >&2; exit 1; }

ask() {
    printf '%s: ' "$1" >&2
    stty -echo
    read -r answer
    stty echo
    echo >&2
    [ -n "$answer" ] || { echo "Nada foi digitado. Cancelado." >&2; exit 1; }
}
trap 'stty echo' EXIT
trap 'exit 1' INT TERM

ask "Token do Docker Hub (cassiocintra)"
docker_hub_token=$answer
ask "Token do GitHub"
github_token=$answer

printf '{"identifier":"cassiocintra","secret":"%s"}' "$docker_hub_token" \
    | curl -sf -o /dev/null -H 'Content-Type: application/json' -d @- https://hub.docker.com/v2/auth/token \
    || { echo "O Docker Hub recusou o token. Nada foi gravado." >&2; exit 1; }
printf 'header = "Authorization: Bearer %s"\n' "$github_token" \
    | curl -sf -o /dev/null -K - https://api.github.com/repos/CassioCintra/ms-auth \
    || { echo "O GitHub recusou o token. Nada foi gravado." >&2; exit 1; }

printf 'DOCKER_HUB_TOKEN=%s\nGITHUB_TOKEN=%s\n' "$docker_hub_token" "$github_token" \
    | kube -n jenkins create secret generic release-tokens --from-env-file=/dev/stdin --dry-run=client -o yaml \
    | kube apply --server-side --force-conflicts -f - >/dev/null
kube -n jenkins rollout restart statefulset/jenkins
kube -n jenkins rollout status statefulset/jenkins --timeout=300s
echo "Tokens gravados no Secret release-tokens, no namespace jenkins."

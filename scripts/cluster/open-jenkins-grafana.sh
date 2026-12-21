#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

forwards=""
stop() { [ -z "$forwards" ] || kill $forwards 2>/dev/null || true; }
trap stop EXIT
trap 'exit 0' INT TERM

answers() { curl -s --max-time 3 "http://localhost:$2/login" | grep -qi "$1"; } # answers <serviço> <porta local>

start_ui() { # start_ui <serviço> <namespace> <porta local> <porta do serviço>
    password=$(kube -n "$2" get secret "$1" -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d)
    if ! answers "$1" "$3"; then
        kubectl --context "k3d-$CLUSTER" -n "$2" port-forward "svc/$1" "$3:$4" >/dev/null 2>&1 &
        forward=$!
        forwards="$forwards $forward"
        attempts=0
        until answers "$1" "$3"; do
            attempts=$((attempts + 1))
            if [ "$attempts" -gt 30 ] || ! kill -0 "$forward" 2>/dev/null; then
                echo "Não consegui abrir o $1. Veja se a porta $3 está em uso por outro programa e se o pod está rodando." >&2
                exit 1
            fi
            sleep 1
        done
    fi
    printf '\n%s\n  endereço: http://localhost:%s\n  usuário:  admin\n  senha:    %s\n' "$1" "$3" "$password"
    xdg-open "http://localhost:$3" >/dev/null 2>&1 || true
}

start_ui jenkins jenkins 8085 8080
start_ui grafana observability 3000 3000

if [ -n "$forwards" ]; then
    printf '\nDeixe este terminal aberto. Ctrl+C encerra o acesso.\n'
    wait
else
    printf '\nOs dois já estavam abertos em outro terminal.\n'
fi

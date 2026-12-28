#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
models="qwen3.5:4b qwen3-embedding:0.6b"
network="k3d-$CLUSTER"

command -v ollama >/dev/null || { echo "Instale o Ollama antes: https://ollama.com/download" >&2; exit 1; }
host=$(docker network inspect "$network" -f '{{(index .IPAM.Config 0).Gateway}}')
subnet=$(docker network inspect "$network" -f '{{(index .IPAM.Config 0).Subnet}}')
if ! grep -qF "\"http://$host:11434\"" "$ROOT/k8s/jenkins/ai-triage.yaml"; then
    echo "O endereço da máquina no cluster é $host. Corrija OLLAMA_URL em k8s/jenkins/ai-triage.yaml e rode de novo." >&2
    exit 1
fi

sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/switchboard.conf >/dev/null <<EOF
[Unit]
After=docker.service

[Service]
Environment="OLLAMA_HOST=$host:11434"
Environment="OLLAMA_NO_CLOUD=1"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama
if command -v ufw >/dev/null; then
    sudo ufw allow proto tcp from "$subnet" to "$host" port 11434 comment "ollama para o cluster $CLUSTER"
fi

curl -sf --retry 10 --retry-delay 1 --retry-connrefused -o /dev/null "http://$host:11434/api/version" \
    || { echo "O Ollama não respondeu em $host:11434. Veja: journalctl -u ollama" >&2; exit 1; }
export OLLAMA_HOST="$host:11434"
for model in $models; do
    ollama show "$model" >/dev/null 2>&1 || ollama pull "$model"
done

if kube -n jenkins exec deployment/ai-triage -- wget -T 5 -qO /dev/null "http://$host:11434/api/version"; then
    echo "Pronto: o ai-triage alcança o Ollama em $host:11434, com os modelos $models."
else
    echo "O Ollama está no ar, mas o ai-triage não o alcança. Confira o firewall." >&2
    exit 1
fi

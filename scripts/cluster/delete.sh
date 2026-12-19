#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"

printf 'Isto apaga o cluster e todos os dados dele. Digite "%s" para confirmar: ' "$CLUSTER"
read -r answer
[ "$answer" = "$CLUSTER" ] || { echo "Cancelado."; exit 1; }
k3d cluster delete "$CLUSTER"

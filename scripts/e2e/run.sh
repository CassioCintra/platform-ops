#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."

compose() { docker compose -f docker-compose.e2e.yml "$@"; }

compose down -v
COMPOSE_PARALLEL_LIMIT=2 compose build
compose up -d
compose up -d --wait ms-auth ms-workspace-management ms-feature-flags ms-audit api-gateway bff-dashboard front-dashboard

PYTHONDONTWRITEBYTECODE=1 python3 scripts/e2e/flow.py

[ -n "${KEEP:-}" ] || compose down -v

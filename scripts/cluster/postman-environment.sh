#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
OUTPUT=${OUTPUT:-$ROOT/postman/$ENVIRONMENT.postman_environment.json}

umask 077
SECRET=$(kube -n "$NAMESPACE" get secret switchboard -o jsonpath='{.data.BFF_DASHBOARD_CLIENT_SECRET}' | base64 -d) \
USERNAME=${1:-} USER_PASSWORD=${2:-} ENVIRONMENT=$ENVIRONMENT GATEWAY_PORT=$GATEWAY_PORT BFF_PORT=$BFF_PORT python3 - > "$OUTPUT" <<'PYTHON'
import json, os

def variable(key, value="", kind="default"):
    return {"key": key, "value": value, "type": kind, "enabled": True}

unknown_id = "00000000-0000-0000-0000-000000000000"
print(json.dumps({
    "name": f"Switchboard {os.environ['ENVIRONMENT']}",
    "_postman_variable_scope": "environment",
    "values": [
        variable("base_url", f"http://localhost:{os.environ['GATEWAY_PORT']}"),
        variable("bff_url", f"http://localhost:{os.environ['BFF_PORT']}"),
        variable("username", os.environ["USERNAME"]),
        variable("password", os.environ["USER_PASSWORD"], "secret"),
        variable("bff_client_secret", os.environ["SECRET"], "secret"),
        variable("workspace_id"),
        variable("member_username", "convidado"),
        variable("invite_id", unknown_id),
        variable("invite_token", unknown_id),
        variable("event_id", unknown_id),
    ],
}, ensure_ascii=False, indent=2))
PYTHON
echo "Ambiente salvo em $OUTPUT"

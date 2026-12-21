#!/bin/sh
# Virada do sub para o UUID: user-ids.sh <versão do ms-auth que emite o UUID>
set -eu
. "$(dirname "$0")/common.sh"
AUTH_VERSION=${1:?Informe a versão do ms-auth que emite o UUID, por exemplo 0.6.0}
NAMESPACE=${TARGET_NAMESPACE:-$NAMESPACE}
INFRA=$NAMESPACE-infra

psql() { kube -n "$INFRA" exec -i postgres-0 -- psql -U postgres -v ON_ERROR_STOP=1 -qtA "$@"; }
count() { psql -d "$1" -c "$2" | tr -d '[:space:]'; }
running_auth() { kube -n "$NAMESPACE" get deployment ms-auth -o jsonpath='{.spec.template.spec.containers[0].image}'; }

echo "Dashboard fora do ar durante a virada."
kube -n "$NAMESPACE" scale deployment/bff-dashboard --replicas=0
kube -n "$NAMESPACE" wait --for=delete pod -l app=bff-dashboard --timeout=120s

until [ "$(running_auth)" = "cassiocintra/ms-auth:$AUTH_VERSION" ] \
    || [ "$(running_auth | sed 's/.*://')" = "$AUTH_VERSION" ]; do
    echo "Esperando o ms-auth $AUTH_VERSION (rodando: $(running_auth)). Faça o merge do PR do ms-auth."
    sleep 20
done
kube -n "$NAMESPACE" rollout status deployment/ms-auth --timeout=600s

echo "Esperando as filas de eventos esvaziarem."
until [ "$(count ms_workspace_management 'SELECT count(*) FROM event_outbox')" = 0 ] \
    && [ "$(count ms_feature_flags_management 'SELECT count(*) FROM flag_event_outbox')" = 0 ]; do
    sleep 5
done
sleep 15

until [ "$(count ms_audit "SELECT count(*) FROM information_schema.columns WHERE table_name = 'audit_events' AND column_name = 'actor_name'")" = 1 ]; do
    echo "Esperando o ms-audit com a coluna actor_name (0.5.0 ou depois)."
    sleep 20
done

users=$(psql -d ms_auth -c "COPY (SELECT username, id, full_name FROM users) TO STDOUT WITH CSV")

convert() { # convert <banco> <comandos SQL que usam a tabela user_ids>
    {
        echo "BEGIN;"
        echo "CREATE TEMP TABLE user_ids (username text PRIMARY KEY, id text NOT NULL, full_name text);"
        echo "COPY user_ids FROM STDIN WITH CSV;"
        echo "$users"
        echo '\.'
        echo "$2"
        echo "COMMIT;"
    } | psql -d "$1"
}

convert ms_workspace_management "
UPDATE workspaces w SET owner_id = u.id FROM user_ids u WHERE w.owner_id = u.username;
UPDATE workspace_members m SET user_id = u.id FROM user_ids u WHERE m.user_id = u.username;
UPDATE applications a SET created_by = u.id FROM user_ids u WHERE a.created_by = u.username;"

convert ms_audit "
UPDATE audit_events e SET actor_name = u.full_name, actor_id = u.id FROM user_ids u WHERE e.actor_id = u.username;
UPDATE audit_events e SET resource_id = u.id FROM user_ids u
 WHERE e.source = 'WORKSPACE_EVENT' AND e.action IN ('MEMBER_ROLE_CHANGED', 'MEMBER_REMOVED') AND e.resource_id = u.username;"

psql -d ms_auth -c "DELETE FROM oauth2_authorization WHERE authorization_grant_type <> 'client_credentials'"
kube -n "$INFRA" exec deploy/redis -- sh -c "redis-cli --scan --pattern 'bff:*' | xargs -r redis-cli del" >/dev/null

uuid="'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\$'"
echo "Sem UUID depois da virada (pessoas que não existem no ms-auth):"
echo "  membros: $(count ms_workspace_management "SELECT count(*) FROM workspace_members WHERE user_id !~ $uuid")"
echo "  donos de workspace: $(count ms_workspace_management "SELECT count(*) FROM workspaces WHERE owner_id !~ $uuid")"
echo "  autores na auditoria: $(count ms_audit "SELECT count(*) FROM audit_events WHERE actor_id !~ $uuid")"

kube -n "$NAMESPACE" scale deployment/bff-dashboard --replicas=1
kube -n "$NAMESPACE" rollout status deployment/bff-dashboard --timeout=300s
echo "Virada concluída. Todos precisam entrar de novo."

# platform-ops

Infraestrutura local compartilhada do **Switchboard**, a plataforma de feature flags por workspace.
Guarda os stacks Docker Compose e os scripts usados para subir e verificar os serviços juntos.

## Repositórios do Switchboard

| Repositório | Papel |
|---|---|
| `feature-flag-annotation` | Lib Spring Boot com `@FeatureFlag` (Maven Central). Lê as flags do Consul KV e acompanha as mudanças. |
| `ms-auth` | Servidor OAuth 2.1/OIDC (Spring Authorization Server). Emite os JWTs com a claim `workspace_id`. |
| `ms-feature-flags-management` | CRUD das flags. Grava o estado no Consul e publica eventos no Kafka (outbox). |
| `ms-workspace-management` | Workspaces, membros (`ADMIN`/`EDITOR`/`VIEWER`), convites por e-mail. |
| `ms-audit` | Consome os eventos do Kafka e guarda o histórico de auditoria. |
| `api-gateway` | Ponto de entrada: valida o JWT e roteia para os serviços. |
| `platform-ops` | Este repositório. |

Ambientes das flags: `dev`, `staging` e `prod`.

## Estrutura

```
platform-ops/
├── docker-compose.consul.yml      # Consul com ACL + ms-auth (stack em uso)
├── docker-compose.e2e.yml        # Todos os serviços, só com o gateway acessível
├── docker-compose.dev.yml        # Complemento que abre as portas para a sua máquina
├── docker/
│   └── consul/setup.sh            # Configura o ACL do Consul (idempotente)
├── scripts/
│   ├── e2e/run.sh                 # Sobe tudo, testa o fluxo completo e desmonta
│   └── consul/verify-jwt-login.sh # Verifica o login JWT e o isolamento por workspace
├── docker-compose.yml             # Legado (Order Platform com Keycloak), ver abaixo
├── docker/postgres, docker/keycloak, .env.example   # Usados só pelo compose legado
└── README.md
```

## Pré-requisitos

- Docker com Compose v2
- `curl` e `jq` (script de verificação) e `python3` (teste ponta a ponta)
- Os repositórios clonados lado a lado (ex.: `~/git/ms-auth` e `~/git/platform-ops`): os composes fazem o build dos serviços a partir de `../<repositório>`

## Consul + ms-auth

```bash
docker compose -f docker-compose.consul.yml up -d --build
./scripts/consul/verify-jwt-login.sh
```

| Serviço | Porta | Observação |
|---|---|---|
| ms-auth | 9000 | Issuer `http://ms-auth:9000` (nome interno da rede) |
| Consul | 8500 | UI e API em `http://localhost:8500`; token de gestão `dev-management-token` |

O `consul-setup` roda uma vez e sai. Ele cria o auth method `ms-auth`, que troca o JWT do
ms-auth (com `aud=consul`) por um token do Consul de até 15 minutos:

| Escopo no JWT | Acesso no Consul |
|---|---|
| `flags:read` | Policy `flags-read-<workspace_id>`: leitura só em `feature-flags/<workspace_id>/` |
| `flags:write` | Papel `flags-writer`: escrita em `feature-flags/` |
| `flags:admin` | Papel `flags-administrator`: cria as policies de leitura de cada workspace |

As chaves seguem `feature-flags/{workspace_id}/{serviço}/{ambiente}/{flag}`. A policy de leitura
de um workspace é criada pelo `ms-feature-flags-management`; até lá, o login das aplicações
desse workspace é recusado.

O Consul roda em modo dev (dados em memória): ao recriar o container, o `consul-setup` roda de
novo e o management recria as chaves e policies no próximo reconcile.

> As credenciais e segredos acima são só para desenvolvimento local.

## Teste ponta a ponta

```bash
./scripts/e2e/run.sh            # sobe, testa e desmonta
KEEP=1 ./scripts/e2e/run.sh     # deixa os serviços no ar no final
docker compose -f docker-compose.e2e.yml down -v
```

Faz o build dos cinco serviços com o código local e verifica login, workspaces, convites, papéis,
flags no Consul e auditoria. Cada execução começa com bancos vazios. Se algo falhar, os serviços
ficam no ar para investigação.

Só o `api-gateway` fica acessível de fora, em `http://localhost:8090`. O teste acessa o Consul, os
e-mails (Mailpit) e as rotas internas pelos endereços da rede do Docker, o que exige Linux.

### Desenvolvimento

Para rodar um serviço pela IDE, o `docker-compose.dev.yml` abre as outras portas só para a sua máquina:

```bash
docker compose -f docker-compose.e2e.yml -f docker-compose.dev.yml up -d --build
```

| Serviço | Endereço |
|---|---|
| ms-auth | `http://localhost:9000` |
| ms-workspace-management | `http://localhost:8082/users/v1` |
| ms-feature-flags-management | `http://localhost:8081/feature-flag/v1` |
| ms-audit | `http://localhost:8084/audit/v1` |
| Consul | `http://localhost:8500` |
| Mailpit (e-mails enviados) | `http://localhost:18025` |
| Postgres, Redis, Kafka | `5432`, `6379`, `9092` |

Pare o container do serviço que for rodar pela IDE. Os tokens e o Kafka usam os nomes da rede interna,
então adicione `127.0.0.1 ms-auth kafka` ao `/etc/hosts`. As portas 8500 e 9000 são as mesmas do
`docker-compose.consul.yml`: pare um antes de subir o outro.

## Compose legado

`docker-compose.yml`, `docker/postgres`, `docker/keycloak` e `.env.example` vêm da antiga Order
Platform (Keycloak, `order-service`, `dashboard-service`) e não são usados pelo Switchboard. O
Keycloak foi substituído pelo `ms-auth`. Serão substituídos pelo compose do ambiente completo.

## Planejado

Compose do ambiente completo (Postgres, Kafka, Consul, Redis, todos os serviços, BFF e front do
dashboard), substituindo o compose legado.

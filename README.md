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
| `ai-triage` | Explica por que um deploy foi revertido e avisa no Discord. Só o Jenkins o usa. |
| `platform-ops` | Este repositório. |

Ambientes das flags: `dev`, `staging` e `prod`.

## Estrutura

```
platform-ops/
├── docker-compose.consul.yml      # Consul com ACL + ms-auth (stack em uso)
├── docker-compose.e2e.yml        # Todos os serviços, só com o gateway acessível
├── docker-compose.dev.yml        # Complemento que abre as portas para a sua máquina
├── docker/
│   ├── consul/setup.sh            # Configura o ACL do Consul (idempotente)
│   ├── jenkins/                   # Imagem do Jenkins com os plugins
│   └── postgres/databases.sql     # Cria o banco de cada serviço
├── k8s/                           # Manifestos do cluster local
├── postman/                       # Collection das APIs, pelo gateway
├── scripts/
│   ├── cluster/                   # Cria, publica, testa e apaga o cluster
│   ├── e2e/run.sh                 # Sobe tudo, testa o fluxo completo e desmonta
│   └── consul/verify-jwt-login.sh # Verifica o login JWT e o isolamento por workspace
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

Faz o build dos sete serviços com o código local e verifica login, workspaces, convites, papéis,
flags no Consul e auditoria. Cada execução começa com bancos vazios. Se algo falhar, os serviços
ficam no ar para investigação.

Só o `api-gateway`, o `bff-dashboard` e o `front-dashboard` ficam acessíveis de fora, em `http://localhost:8090`, `http://localhost:8093` e `http://localhost:8096`. O teste acessa o Consul, os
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

## Cluster Kubernetes

Um cluster local (k3d) com o ambiente de prod e o Jenkins.
Requer `k3d`, `kubectl` e `openssl`.

| | |
|---|---|
| Gateway | `http://localhost:8090` |
| Dashboard | `http://app.switchboard.io` |
| BFF do dashboard | `http://localhost:8093` |
| Microsserviços e gateway | `switchboard` |
| Postgres, Kafka, Redis e Consul | `switchboard-infra` |
| E-mails | Resend |

O dashboard de prod responde na porta 80 com o nome `app.switchboard.io`, o mesmo dos links dos e-mails. Para o nome funcionar na máquina, acrescente-o à linha do `127.0.0.1` no `/etc/hosts` (`127.0.0.1 localhost app.switchboard.io`). Ele também abre em `http://localhost:8096`, mas o BFF só aceita login vindo de `http://app.switchboard.io`.

Ele não tem relação com os ambientes `dev`, `staging` e `prod` das flags, que existem dentro dele.

| Comando | O que faz |
|---|---|
| `./scripts/cluster/create.sh` | Cria o cluster, gera as senhas e publica os serviços |
| `./scripts/cluster/deploy.sh ms-auth` | Constrói e publica um serviço; sem argumentos, publica todos |
| `./scripts/cluster/apply.sh` | Reaplica os manifestos com as imagens que já estão rodando e as variáveis da `main` |
| `./scripts/cluster/jenkins.sh` | Instala ou atualiza o Jenkins, o `ai-triage` e o banco dele, mantendo a versão do `ai-triage` que já estiver rodando |
| `./scripts/cluster/observability.sh` | Instala ou atualiza o Grafana e o Loki |
| `./scripts/cluster/alerts-email.sh <e-mail>` | Liga os avisos do Grafana por e-mail (usa a chave do Resend do Secret `switchboard`) |
| `./scripts/cluster/open-jenkins-grafana.sh` | Mostra as senhas do Jenkins e do Grafana e abre os dois no navegador, até o Ctrl+C |
| `./scripts/cluster/credentials.sh` | Pede os tokens do Docker Hub e do GitHub e os guarda para os releases |
| `./scripts/cluster/email-key.sh` | Pede a chave de API do Resend, guarda no Secret `switchboard` e reinicia o `ms-workspace-management` |
| `./scripts/cluster/discord-webhook.sh` | Pede a URL do webhook do Discord que recebe os avisos de rollback e a guarda no Secret `ai-triage` |
| `./scripts/cluster/ollama.sh` | Deixa o Ollama desta máquina acessível ao cluster, só com modelos locais, e baixa os modelos do `ai-triage` (pede a senha de administrador) |
| `./scripts/cluster/user-ids.sh <versão do ms-auth>` | Virada do `sub` para o UUID: tira o dashboard do ar, espera o ms-auth informado, troca nome de usuário por UUID nos bancos do workspace e da auditoria, apaga as sessões e volta o dashboard |
| `./scripts/cluster/e2e.sh [imagem...]` | Teste ponta a ponta em uma cópia temporária, trocando só as imagens informadas (`KEEP=1` a mantém) |
| `k3d cluster stop switchboard` / `start` | Desliga e liga, mantendo os dados |
| `./scripts/cluster/delete.sh` | Apaga o cluster e os dados, com confirmação |

- **Acesso:** só o gateway, o BFF e o dashboard. A porta 8090 é a mesma do `docker-compose.e2e.yml`: desligue um antes de subir o outro.
- **Logs:** no Grafana, com todos os pods juntos ([Observabilidade](#observabilidade)). Para um pod só, abra o Freelens e escolha o cluster `k3d-switchboard` e o namespace. No terminal: `kubectl -n switchboard logs -f deployment/ms-auth`.
- **Consul:** `kubectl -n switchboard-infra port-forward svc/consul 8500`.
- **Rede:** a infraestrutura só aceita conexões dos serviços do próprio ambiente. Os serviços continuam usando nomes curtos (`kafka`, `postgres`), resolvidos pelo `dnsConfig` de cada overlay.
- **Front:** só alcança o BFF, por regra de rede. O navegador usa só o endereço do front, que repassa `/api` e `/auth`.
- **BFF:** só alcança o gateway e o Redis, por regra de rede. Trocar o Secret `bff-dashboard` encerra as sessões abertas.
- **Senhas e chave de assinatura:** geradas na criação e guardadas nos Secrets `switchboard`, `ms-auth-signing-key` e `bff-dashboard`. Não ficam em arquivo nem no git.
- **Versões:** a imagem leva o commit do serviço, com `-dirty` quando há mudanças sem commit.
- **Dados:** Postgres, Kafka e Consul guardam em disco; Redis, só em memória.

Os manifestos ficam em `k8s/base`, separados em `infrastructure` e `services`; `k8s/overlays` muda só os namespaces e a porta.

> O gateway vê todas as conexões com o IP do balanceador do cluster, então o limite de tentativas de login é compartilhado.

### Jenkins

```bash
./scripts/cluster/jenkins.sh
kubectl -n jenkins port-forward svc/jenkins 8085:8080
kubectl -n jenkins get secret jenkins -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d
```

Abra `http://localhost:8085` com o usuário `admin`.

O job `<serviço>-release` publica a `main` em prod a cada merge, consultando o GitHub a cada 2 minutos. Ele calcula a versão pelos commits
desde a maior tag (`fix` e `perf` sobem o patch, `feat` o minor, `!` o major; em `0.x`, `!` sobe só o minor), roda os
testes, publica `cassiocintra/<serviço>:<versão>` no Docker Hub, cria a tag `v<versão>` no GitHub e atualiza prod.
Se o pod novo não ficar pronto em 5 minutos, a versão anterior volta.
Sem commits desses tipos, não faz nada; se a versão da `main` já foi publicada, só refaz o deploy.

- **Tokens dos releases:** rode `credentials.sh` no seu terminal; ele reinicia o Jenkins. Repita ao recriar o cluster ou quando um token vencer.
- **Configuração:** jobs, pipeline e plugins ficam em `k8s/jenkins` e `docker/jenkins`. Mude os arquivos e rode `jenkins.sh` de novo; o que for mudado pela tela se perde.
- **Builds:** um por vez, em um pod com Docker próprio. Esse pod é privilegiado, então só constrói a `main`, nunca PRs de forks.
- **Variáveis:** se o repositório do serviço tiver `k8s/common.env` (valores iguais em prod e no e2e), `k8s/prod.env` ou os dois, todo deploy cria com eles um ConfigMap `<serviço>-<versão>-<resumo do conteúdo>` e troca a imagem e as variáveis juntas. Os arquivos vêm sempre da `main` no momento do deploy, qualquer que seja a versão. Se a versão e as variáveis forem as que já estão rodando, nada reinicia. A volta automática restaura as duas. Todos os serviços usam esse formato.
- **Deploy manual:** o job `deploy` ("Construir com parâmetros") pede o serviço e a versão (`0.4.0`), e com a versão em branco usa a que está rodando. Ele confere se a imagem existe no Docker Hub e faz o deploy com as variáveis da `main`, sem testar nem gerar imagem. Serve para levar uma mudança só de variáveis (commit `chore`) e para voltar a uma versão anterior. Ao voltar para antes de uma variável renomeada, a versão antiga não encontra o nome antigo: mantenha os dois nomes por um tempo.
- **Triagem do rollback:** antes de voltar a versão, o deploy lê o estado, os eventos e os logs do pod que falhou; depois, envia tudo ao `ai-triage`, no namespace `jenkins`. Ele esconde os segredos, devolve a causa provável e avisa no Discord. A resposta fica na página da build, em `rollback-triage.json`. O texto original não é impresso nem arquivado. Se o `ai-triage` não responder, o rollback acontece do mesmo jeito, sem diagnóstico.
- **Sugestão da IA:** quando as regras do `ai-triage` não acham a causa, um modelo local sugere uma, em um segundo aviso no Discord. O Ollama roda direto na máquina, para usar a placa de vídeo, e atende só no endereço da rede do k3d (`172.18.0.1:11434`). No terminal, use `OLLAMA_HOST=172.18.0.1 ollama list`. Ele não tem senha: qualquer pod do cluster consegue usá-lo. Com o Ollama desligado, valem as regras. Se o cluster for recriado com outro endereço, o `ollama.sh` avisa.
- **Histórico de falhas:** o segundo aviso também mostra a falha anterior mais parecida. Fica em um Postgres próprio, com `pgvector`, no namespace `jenkins`, para a triagem não depender do banco dos serviços. Só o `ai-triage` o alcança, e a senha é gerada pelo `jenkins.sh` no Secret `ai-triage-postgres`. Sem o banco, a triagem continua sem o histórico. Para consultar: `kubectl -n jenkins exec -it ai-triage-postgres-0 -- psql -U ai_triage`.
- **Manifestos:** o resto do que está em `k8s/` aqui é aplicado com `apply.sh`.

### Observabilidade

```bash
./scripts/cluster/observability.sh
kubectl -n observability port-forward svc/grafana 3000
kubectl -n observability get secret grafana -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d
```

Abra `http://localhost:3000` com o usuário `admin`. Na pasta **Switchboard**:

- **Logs das requisições:** cole um correlator para ver a requisição inteira, do BFF aos microsserviços, ou filtre por serviço, nível e texto.
- **Tráfego:** requisições, erros, rotas mais lentas, logins e e-mails de convite, contados a partir dos logs.
- **Serviços:** métricas do Prometheus: requisições e p95, memória e CPU de cada pod contra o limite, reinícios, heap e GC da JVM, event loop do BFF, pool do Postgres e atraso da auditoria no Kafka.
- **Rastros:** em **Explore › Tempo**, busque por serviço ou cole um trace ID. Cada linha de log traz o trace ID no segundo colchete (`[correlator] [trace]`); no Loki, o botão **Trace** abre o rastro, e no Tempo, **Logs for this span** volta aos logs.

- **Coleta:** o Alloy lê os logs dos pods de `switchboard` e `switchboard-infra` pela API do cluster, só com permissão de leitura, e envia ao Loki. Os serviços não mudam.
- **Métricas:** o Prometheus lê os pods de `switchboard` com a anotação `prometheus.io/scrape` (caminho em `prometheus.io/path`, porta `http`): `/actuator/prometheus` nos serviços Java e `/metrics` no BFF. Memória e CPU vêm do kubelet; reinícios e limites, do kube-state-metrics. Leitura a cada 30 s.
- **Alertas:** por e-mail (`alerts-email.sh <e-mail>`): 5xx acima de 5%, linhas ERROR, fila de eventos parada, muitos logins recusados, pod reiniciando, memória acima de 90% do limite, auditoria atrasada no Kafka e serviço sem responder às métricas. Ficam em `k8s/observability/alerting.yaml`.
- **Rastreamento:** os serviços Java enviam os rastros ao Tempo pelo Micrometer Tracing (OTLP em `tempo.observability:4318`, variável `MANAGEMENT_OPENTELEMETRY_TRACING_EXPORT_OTLP_ENDPOINT` no `k8s/common.env` de cada um); o BFF, por `TRACING_ENDPOINT`. Sem a variável, nada é enviado. Todas as requisições são rastreadas. A ida ao Kafka sai do envio da fila (outbox) e chega à auditoria, num rastro próprio, separado da requisição que gerou o evento.
- **Retenção:** 7 dias, em disco (logs, métricas e rastros).
- **Convites:** o token que aparece no caminho `/invites/<token>` vira `***` antes de ser guardado.
- **Configuração:** o painel e a coleta ficam em `k8s/observability`. Mude os arquivos e rode `observability.sh` de novo; mudanças feitas pela tela se perdem.

## Postman

```bash
./scripts/cluster/postman-environment.sh <usuário> <senha>
```

Gera `postman/prod.postman_environment.json` com o secret do cluster atual (fora do git). No Postman, importe esse
arquivo e o `postman/switchboard.postman_collection.json`, escolha o ambiente **Switchboard prod** e rode a pasta
**1. Login**. Depois disso, a collection renova os tokens e entra no `workspace_id` do ambiente sozinha.

Todas as chamadas passam pelo gateway e levam um `X-Correlator` que começa com `postman-`.
Gere o ambiente de novo sempre que recriar o cluster.

## Planejado

Front do dashboard.

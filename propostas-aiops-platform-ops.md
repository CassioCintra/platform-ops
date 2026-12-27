# Propostas de AIOps para o `platform-ops`

Este documento reúne duas propostas para adicionar triagem assistida por IA ao `platform-ops` (stack Switchboard em `k3d`), centralizadas em um único serviço leve (`ai-triage`) no namespace `observability`, sem conceder permissão de escrita no cluster.

## Arquitetura proposta

Um único serviço HTTP interno (`ai-triage`), implantado no namespace `observability`, concentra:

- Cliente de LLM (Ollama local ou API compatível)
- Sanitização de dados sensíveis antes do envio ao modelo
- Integração de leitura com o Loki
- Reaproveitamento da chave do Resend já mantida em `Secret` no cluster para envio de e-mail
- Dois endpoints internos:
  - `POST /webhook/grafana`
  - `POST /webhook/jenkins`

---

## 1. Webhook de enriquecimento de alertas (Grafana + Loki + Tempo)

O Grafana Alerting envia um `POST` em JSON para um *contact point* do tipo `webhook` contendo `alerts`, `labels`, `annotations`, `startsAt` e `status`. Em vez de enviar o e-mail cru diretamente do Grafana, o `ai-triage` recebe o disparo, coleta o contexto no Loki, monta o link do rastro no Tempo e envia o resumo enriquecido.

### Fluxo

1. **Consultar o Loki na janela do alerta:** buscar de `startsAt - 5m` até `now` em `/loki/api/v1/query_range` usando os labels do alerta (por exemplo, `{namespace="switchboard", app="<serviço>"} |= "ERROR"`).
2. **Extrair `[correlator]` e `[trace]`:** capturar os IDs das primeiras ocorrências e consultar novamente o Loki pelo `correlator` para reconstruir a linha do tempo do BFF até o microsserviço.
3. **Sanitizar e resumir com LLM:** enviar apenas as linhas deduplicadas e mascaradas (`Authorization`, `Bearer` e `password`, além do `/invites/***` já tratado pelo Alloy), pedindo um JSON curto com `causa_provavel`, `evidencia` e `proximo_passo`.
4. **Montar o link direto para o Tempo:** gerar o endereço do `/explore` no Grafana apontando para o `trace_id` encontrado.
5. **Configurar em `k8s/observability/alerting.yaml`:** direcionar o *receiver* padrão para o webhook interno do `ai-triage`, mantendo o contato de e-mail direto como fallback caso o serviço esteja indisponível.

### Configuração do receiver (`k8s/observability/alerting.yaml`)

```yaml
receivers:
  - name: ai-triage-webhook
    webhook_configs:
      - url: http://ai-triage.observability.svc.cluster.local:8080/webhook/grafana
        send_resolved: false
        max_alerts: 5
```

### Implementação de referência (`app.py`)

```python
import os
import re
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import httpx
from fastapi import FastAPI, Request

app = FastAPI()

LOKI_URL = os.getenv("LOKI_URL", "http://loki.observability.svc.cluster.local:3100")
GRAFANA_URL = os.getenv("GRAFANA_URL", "http://localhost:3000")
LLM_URL = os.getenv("LLM_URL", "http://ollama.observability.svc.cluster.local:11434/api/generate")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5-coder:7b")

ID_PATTERN = re.compile(r"\[([^\]]+)\]\s+\[([0-9a-fA-F]{16,32})\]")
SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+[a-z0-9\-._~+/]+=*|password["']?\s*[:=]\s*["']?[^\s,"']+)"
)


def sanitize(text: str) -> str:
    return SECRET_PATTERN.sub("[REDACTED]", text)


async def query_loki(logql: str, start_ns: int, end_ns: int, limit: int = 40) -> list[str]:
    params = {
        "query": logql,
        "start": str(start_ns),
        "end": str(end_ns),
        "limit": str(limit),
    }
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(f"{LOKI_URL}/loki/api/v1/query_range", params=params)
        r.raise_for_status()
        lines = []
        for stream in r.json().get("data", {}).get("result", []):
            for _, line in stream.get("values", []):
                lines.append(sanitize(line))
        return lines


async def summarize(context: str) -> dict:
    prompt = (
        "Você é SRE de uma stack Java Spring Boot + Kafka + Consul + Postgres em k3d. "
        "Responda APENAS em JSON com as chaves: causa_provavel, evidencia, proximo_passo.\n\n"
        f"{context[:6000]}"
    )
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            LLM_URL,
            json={
                "model": LLM_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
            },
        )
        r.raise_for_status()
        return json.loads(r.json()["response"])


@app.post("/webhook/grafana")
async def grafana_webhook(req: Request):
    payload = await req.json()
    now = datetime.now(timezone.utc)
    start_ns = int((now - timedelta(minutes=5)).timestamp() * 1e9)
    end_ns = int(now.timestamp() * 1e9)

    enriched = []
    for alert in payload.get("alerts", []):
        labels = alert.get("labels", {})
        ns = labels.get("namespace", "switchboard")
        svc = labels.get("service") or labels.get("app") or ""
        selector = f'{{namespace="{ns}"' + (f', app="{svc}"' if svc else "") + '} |= "ERROR"'
        lines = await query_loki(selector, start_ns, end_ns)

        trace_link = None
        for line in lines:
            m = ID_PATTERN.search(line)
            if m:
                correlator, trace_id = m.groups()
                trace_lines = await query_loki(
                    f'{{namespace="{ns}"}} |= "{correlator}"',
                    start_ns,
                    end_ns,
                    limit=30,
                )
                if trace_lines:
                    lines = trace_lines
                panes = quote(
                    json.dumps(
                        {"a": {"datasource": "tempo", "queries": [{"query": trace_id}]}}
                    )
                )
                trace_link = f"{GRAFANA_URL}/explore?left={panes}"
                break

        summary = await summarize(
            "\n".join(lines) or json.dumps(alert.get("annotations", {}))
        )
        enriched.append(
            {
                "alert": labels.get("alertname"),
                "trace_link": trace_link,
                "summary": summary,
            }
        )

    return {"items": enriched}
```

---

## 2. Resumo automático no rollback do Jenkins

Nos jobs `<serviço>-dev` e `<serviço>-release`, quando o pod novo não fica pronto em 5 minutos, o pipeline restaura a imagem e o `ConfigMap` anteriores. A chamada de triagem deve acontecer **logo após concluir o rollback**, para nunca atrasar a recuperação do serviço.

### Fluxo

1. **Coletar evidências do pod que falhou:** capturar os últimos eventos do namespace filtrados pelo serviço, as últimas 60 linhas de log do container atual e as últimas 40 linhas com `--previous` (caso tenha reiniciado).
2. **Enviar para `/webhook/jenkins` com timeout curto:** manter `set +e` e tratamento de exceção para que uma lentidão ou indisponibilidade do LLM nunca trave o executor único do Jenkins nem altere o status final `FAILURE` da build.
3. **Persistir na página da build:** gravar a resposta em `rollback-triage.json` e publicar com `archiveArtifacts`.

### Helper Groovy para o `Jenkinsfile`

```groovy
def reportRollbackTriage(String namespace, String service, String version, String configMapName) {
    withEnv([
        "NS=${namespace}",
        "SVC=${service}",
        "VER=${version}",
        "CM=${configMapName}"
    ]) {
        sh '''
            set +e
            POD=$(kubectl -n "$NS" get pods -l "app=$SVC" --sort-by=.metadata.creationTimestamp -o jsonpath='{.items[-1].metadata.name}' 2>/dev/null)
            EVENTS=$(kubectl -n "$NS" get events --sort-by=.lastTimestamp 2>/dev/null | grep "$SVC" | tail -n 20)
            LOGS=$(kubectl -n "$NS" logs "$POD" --tail=60 2>/dev/null)
            PREV_LOGS=$(kubectl -n "$NS" logs "$POD" --previous --tail=40 2>/dev/null)

            export EVENTS LOGS PREV_LOGS
            python3 - <<'PY' > rollback-triage.json
import json, os, urllib.request

body = json.dumps({
    "namespace": os.environ["NS"],
    "service": os.environ["SVC"],
    "version": os.environ["VER"],
    "configMap": os.environ["CM"],
    "events": os.environ.get("EVENTS", ""),
    "logs": os.environ.get("LOGS", ""),
    "previousLogs": os.environ.get("PREV_LOGS", ""),
}).encode()

req = urllib.request.Request(
    "http://ai-triage.observability.svc.cluster.local:8080/webhook/jenkins",
    data=body,
    headers={"Content-Type": "application/json"},
)
try:
    with urllib.request.urlopen(req, timeout=20) as resp:
        print(resp.read().decode())
except Exception as exc:
    print(json.dumps({"erro_triagem": str(exc)}))
PY
            cat rollback-triage.json
        '''
        archiveArtifacts artifacts: 'rollback-triage.json', allowEmptyArchive: true
    }
}
```

---

## Cuidados de operação no `platform-ops`

- **RBAC mínimo:** como o `ai-triage` consulta o Loki via HTTP e recebe os eventos e logs enviados diretamente pelo Jenkins, ele dispensa `ServiceAccount` com permissão na API do Kubernetes.
- **Instalação declarativa:** versionar os manifestos em `k8s/observability/ai-triage.yaml` e aplicá-los pelo `./scripts/cluster/observability.sh`, mantendo a regra de não alterar configuração manualmente pela interface.
- **Credenciais fora do git:** ler a chave do Resend diretamente do `Secret` já existente no cluster.

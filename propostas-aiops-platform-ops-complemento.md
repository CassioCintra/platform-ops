# Código complementar para `propostas-aiops-platform-ops.md`

Este arquivo complementa a primeira versão de `propostas-aiops-platform-ops.md` com:

- Endpoint de saúde (`GET /healthz`)
- Envio de e-mail HTML via Resend (`send_resend_email` e `format_email_html`)
- Handler completo `POST /webhook/jenkins`
- Chamada do envio de e-mail no `POST /webhook/grafana`
- Trecho para aplicar o manifesto no `./scripts/cluster/observability.sh`

## Imports e variáveis de ambiente adicionais (`app.py`)

Adicione o import `html` e as variáveis do Resend junto às variáveis já declaradas na primeira versão:

```python
import html

RESEND_API_URL = os.getenv("RESEND_API_URL", "https://api.resend.com/emails")
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
ALERT_EMAIL_FROM = os.getenv("ALERT_EMAIL_FROM", "alerts@switchboard.io")
ALERT_EMAIL_TO = os.getenv("ALERT_EMAIL_TO", "")
```

Ajuste também `sanitize` para aceitar `None` com segurança:

```python
def sanitize(text: str) -> str:
    return SECRET_PATTERN.sub("[REDACTED]", text or "")
```

## Funções de envio de e-mail via Resend e healthcheck

```python
async def send_resend_email(subject: str, html_body: str) -> bool:
    if not RESEND_API_KEY or not ALERT_EMAIL_TO:
        return False

    recipients = [addr.strip() for addr in ALERT_EMAIL_TO.split(",") if addr.strip()]
    if not recipients:
        return False

    payload = {
        "from": ALERT_EMAIL_FROM,
        "to": recipients,
        "subject": subject,
        "html": html_body,
    }
    headers = {
        "Authorization": f"Bearer {RESEND_API_KEY}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(RESEND_API_URL, headers=headers, json=payload)
        r.raise_for_status()
        return True


def format_email_html(title: str, summary: dict, trace_link: str | None = None) -> str:
    causa = html.escape(str(summary.get("causa_provavel", "-")))
    evidencia = html.escape(str(summary.get("evidencia", "-")))
    proximo = html.escape(str(summary.get("proximo_passo", "-")))
    link_html = (
        f'<p><a href="{html.escape(trace_link)}">Abrir rastro no Tempo</a></p>'
        if trace_link
        else ""
    )
    return (
        f"<h3>{html.escape(title)}</h3>"
        f"<p><strong>Causa provável:</strong> {causa}</p>"
        f"<p><strong>Evidência:</strong> {evidencia}</p>"
        f"<p><strong>Próximo passo:</strong> {proximo}</p>"
        f"{link_html}"
    )


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
```

## Envio de e-mail dentro de `POST /webhook/grafana`

Logo após `summary = await summarize(...)` no loop de alertas da primeira versão, dispare o e-mail e inclua `email_sent` no item retornado:

```python
        alert_name = labels.get("alertname", "Alerta Switchboard")
        email_sent = await send_resend_email(
            subject=f"[Switchboard] {alert_name} ({ns})",
            html_body=format_email_html(f"{alert_name} — {ns}", summary, trace_link),
        )
        enriched.append(
            {
                "alert": alert_name,
                "trace_link": trace_link,
                "email_sent": email_sent,
                "summary": summary,
            }
        )
```

## Handler completo `POST /webhook/jenkins`

```python
@app.post("/webhook/jenkins")
async def jenkins_webhook(req: Request):
    payload = await req.json()
    namespace = str(payload.get("namespace", "switchboard"))
    service = str(payload.get("service", "desconhecido"))
    version = str(payload.get("version", "desconhecida"))
    config_map = str(payload.get("configMap", ""))

    context = "\n".join(
        [
            f"Namespace: {namespace}",
            f"Serviço: {service}",
            f"Versão revertida: {version}",
            f"ConfigMap: {config_map}",
            "--- Eventos do namespace ---",
            sanitize(str(payload.get("events", ""))),
            "--- Logs do container atual ---",
            sanitize(str(payload.get("logs", ""))),
            "--- Logs do container anterior (--previous) ---",
            sanitize(str(payload.get("previousLogs", ""))),
        ]
    )

    summary = await summarize(context)
    title = f"Rollback Jenkins: {service}:{version} ({namespace})"
    email_sent = await send_resend_email(
        subject=f"[Switchboard] {title}",
        html_body=format_email_html(title, summary),
    )
    return {
        "namespace": namespace,
        "service": service,
        "version": version,
        "configMap": config_map,
        "email_sent": email_sent,
        "summary": summary,
    }
```

## Aplicação no `./scripts/cluster/observability.sh`

```bash
kubectl apply -f k8s/observability/ai-triage.yml
```

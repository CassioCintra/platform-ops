import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from client import (CONSUL, FRONT, GATEWAY, MAILPIT, MS_AUTH, PASSWORD, WORKSPACE_SERVICE,
                    Dashboard, UserSession, application_token, call, claims, consul_login, environment,
                    paused, request_application_token, wait_for)

ACME = "7a1c0e2e-4d5b-4c8e-9f10-2b3c4d5e6f70"
ACME_URL = f"{GATEWAY}/workspaces/{ACME}"
INVITES_URL = f"{ACME_URL}/invites"
WORKSPACE_DB = "ms_workspace_management"
results = []
ID = {}


def check(name, passed, detail=""):
    results.append(bool(passed))
    print(f"PASS {name}" if passed else f"FAIL {name}  -> {detail}", flush=True)


def check_status(name, expected, response):
    check(name, response[0] == expected, response)
    return response[1]


def create_users():
    for username in ("ana", "bob", "carol"):
        created = check_status(f"cadastro de {username}", 201, call("POST", f"{GATEWAY}/auth/register", body={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "fullName": f"{username.title()} Test",
        }))
        ID[username] = created["id"]


def create_acme_with_ana_as_admin():
    environment.sql(WORKSPACE_DB, f"""
        INSERT INTO workspaces (id, name, slug, owner_id) VALUES ('{ACME}', 'Acme', 'acme', '{ID["ana"]}');
        INSERT INTO workspace_members (workspace_id, user_id, email, role)
        VALUES ('{ACME}', '{ID["ana"]}', 'ana@example.com', 'ADMIN');
    """)


def test_workspaces(ana, bob):
    def my_workspaces():
        return call("GET", f"{GATEWAY}/me/workspaces", ana)[1]

    def my_workspace_ids():
        return [workspace["id"] for workspace in my_workspaces()]

    first = my_workspaces()[0]
    check("ana é ADMIN e ainda não acessou", (first["role"], first["lastAccessedAt"]) == ("ADMIN", None), first)

    beta = check_status("criar workspace", 201,
                        call("POST", f"{GATEWAY}/workspaces", ana, {"name": "Beta", "slug": "beta"}))["id"]
    call("POST", f"{GATEWAY}/workspaces/{beta}/access", ana)
    check_status("registrar acesso", 204, call("POST", f"{ACME_URL}/access", ana))
    check("último acessado vem primeiro", my_workspace_ids() == [ACME, beta], my_workspace_ids())
    call("POST", f"{GATEWAY}/workspaces/{beta}/access", ana)
    check("trocar de workspace muda a ordem", my_workspace_ids() == [beta, ACME], my_workspace_ids())

    check_status("quem não é membro recebe 403", 403, call("POST", f"{ACME_URL}/access", bob))
    check_status("sem token recebe 401", 401, call("GET", f"{ACME_URL}/members"))
    return beta


def emails_to(address):
    messages = call("GET", f"{MAILPIT}/messages")[1]["messages"]
    return [message for message in messages if message["To"][0]["Address"] == address]


def invite_token_sent_to(address):
    message = wait_for(lambda: emails_to(address))[0]
    html = call("GET", f"{MAILPIT}/message/{message['ID']}")[1]["HTML"]
    return re.search(r"/invites#([0-9a-f-]{36})", html).group(1)


def accept_invite(user, token):
    return call("POST", f"{GATEWAY}/invites/accept", user, {"token": token})


def test_expired_invite_is_renewed(ana, bob, carol):
    bob_as_editor = {"email": "bob@example.com", "role": "EDITOR"}
    bob_as_viewer = {"email": "bob@example.com", "role": "VIEWER"}

    invite = check_status("ADMIN convida", 201, call("POST", INVITES_URL, ana, bob_as_editor))
    token = invite_token_sent_to("bob@example.com")
    check_status("convite válido repetido dá 409", 409, call("POST", INVITES_URL, ana, bob_as_editor))

    environment.sql(WORKSPACE_DB, f"""
        UPDATE invites SET expires_at = NOW() AT TIME ZONE 'utc' - INTERVAL '1 day' WHERE id = '{invite["id"]}'
    """)
    listed = call("GET", INVITES_URL, ana)[1]
    check("lista mostra EXPIRED", [item["status"] for item in listed] == ["EXPIRED"], listed)
    info = call("POST", f"{GATEWAY}/invites/info", body={"token": token})[1]
    check("link público mostra EXPIRED", info["status"] == "EXPIRED", info)
    check_status("aceitar convite vencido dá 410", 410, accept_invite(bob, token))

    renewed = check_status("convidar de novo renova", 201, call("POST", INVITES_URL, ana, bob_as_viewer))
    check("renovação mantém o convite e troca o papel",
          (renewed["id"], renewed["role"], renewed["status"]) == (invite["id"], "VIEWER", "PENDING"), renewed)
    check("renovação manda outro e-mail", wait_for(lambda: len(emails_to("bob@example.com")) == 2))
    check_status("reenviar convite", 200, call("POST", f"{INVITES_URL}/{invite['id']}/resend", ana))
    check("um e-mail por envio", wait_for(lambda: len(emails_to("bob@example.com")) == 3))

    check_status("outra pessoa não aceita o convite", 403, accept_invite(carol, token))
    accepted = check_status("convidado aceita com o link original", 200, accept_invite(bob, token))
    check("aceite devolve o workspace", accepted["workspaceId"] == ACME, accepted)


def test_revoked_invite(ana, carol):
    invite = call("POST", INVITES_URL, ana, {"email": "carol@example.com", "role": "EDITOR"})[1]
    token = invite_token_sent_to("carol@example.com")
    check_status("revogar convite", 204, call("DELETE", f"{INVITES_URL}/{invite['id']}", ana))
    check_status("convite revogado não entra", 404, accept_invite(carol, token))
    check_status("revogar de novo dá 409", 409, call("DELETE", f"{INVITES_URL}/{invite['id']}", ana))


def change_role(admin, username, role, base_url=ACME_URL):
    return call("PATCH", f"{base_url}/members/{username}/role", admin, {"role": role})


def invite_email_of(token, address):
    listed = call("GET", INVITES_URL, token)[1]
    found = next((invite for invite in listed if invite["email"] == address), {})
    return found.get("emailStatus"), found.get("emailFailure")


def queued_email(invite_id):
    return environment.sql(WORKSPACE_DB, f"""
        SELECT status || ':' || attempts FROM invite_emails WHERE invite_id = '{invite_id}'
    """).strip()


def test_invite_email_queue(ana_session):
    ana = ana_session.workspace_token(ACME)
    dave = {"email": "dave@example.com", "role": "VIEWER"}
    created = check_status("convite responde sem esperar o e-mail", 201, call("POST", INVITES_URL, ana, dave))
    check("convite nasce com o e-mail na fila", created.get("emailStatus") == "SENDING", created)
    check("lista mostra o e-mail enviado",
          wait_for(lambda: invite_email_of(ana, "dave@example.com") == ("SENT", None)),
          invite_email_of(ana, "dave@example.com"))
    check("o e-mail chega", wait_for(lambda: emails_to("dave@example.com")))

    erin = {"email": "erin@example.com", "role": "VIEWER"}
    with paused("mailpit"):
        invite = check_status("convida com o provedor fora do ar", 201, call("POST", INVITES_URL, ana, erin))
        check("falha passageira espera a próxima tentativa",
              wait_for(lambda: queued_email(invite["id"]) == "SENDING:1", timeout=60), queued_email(invite["id"]))
        check("lista continua mostrando o envio", invite_email_of(ana, "erin@example.com") == ("SENDING", None),
              invite_email_of(ana, "erin@example.com"))
    environment.sql(WORKSPACE_DB, f"""
        UPDATE invite_emails SET next_attempt_at = next_attempt_at - INTERVAL '1 minute'
        WHERE invite_id = '{invite["id"]}'
    """)
    check("com o provedor de volta, a nova tentativa envia",
          wait_for(lambda: queued_email(invite["id"]) == "SENT:2", timeout=60), queued_email(invite["id"]))
    check("o e-mail chega depois da falha", wait_for(lambda: emails_to("erin@example.com")))


def test_roles(ana, bob):
    def admin_only_statuses():
        return [
            call("POST", INVITES_URL, bob, {"email": "x@example.com", "role": "ADMIN"})[0],
            call("GET", INVITES_URL, bob)[0],
            change_role(bob, ID["bob"], "ADMIN")[0],
            call("DELETE", f"{ACME_URL}/members/{ID['ana']}", bob)[0],
        ]

    check("VIEWER não gerencia membros nem convites", admin_only_statuses() == [403] * 4, admin_only_statuses())
    check_status("VIEWER vê os membros", 200, call("GET", f"{ACME_URL}/members", bob))
    check_status("ADMIN muda o papel", 204, change_role(ana, ID["bob"], "EDITOR"))
    check("EDITOR não gerencia membros nem convites", admin_only_statuses() == [403] * 4, admin_only_statuses())

    check_status("último ADMIN não é rebaixado", 409, change_role(ana, ID["ana"], "VIEWER"))
    check_status("último ADMIN não é removido", 409, call("DELETE", f"{ACME_URL}/members/{ID['ana']}", ana))
    change_role(ana, ID["bob"], "ADMIN")
    check_status("promoção vale na hora", 200, call("GET", INVITES_URL, bob))


def test_admins_demoting_each_other(ana, bob, attempts=40):
    direct_url = f"{WORKSPACE_SERVICE}/workspaces/{ACME}"
    outcomes = []
    with ThreadPoolExecutor(2) as pool:
        for _ in range(attempts):
            environment.sql(WORKSPACE_DB, f"UPDATE workspace_members SET role = 'ADMIN' WHERE workspace_id = '{ACME}'")
            demotions = [
                pool.submit(change_role, ana, ID["bob"], "VIEWER", direct_url),
                pool.submit(change_role, bob, ID["ana"], "VIEWER", direct_url),
            ]
            outcomes.append(sorted(demotion.result()[0] for demotion in demotions))
    check(f"{attempts} rebaixamentos simultâneos sempre deixam um ADMIN",
          all(outcome in ([204, 403], [204, 409]) for outcome in outcomes), outcomes)
    environment.sql(WORKSPACE_DB, f"UPDATE workspace_members SET role = 'ADMIN' WHERE workspace_id = '{ACME}'")


def test_workspace_tokens(ana_session, bob_session, other_workspace):
    ana, bob = ana_session.identity, bob_session.identity

    token = ana_session.workspace_token(ACME)
    issued = claims(token)
    check("token do workspace traz workspace e papel",
          (issued["workspace_id"], issued["role"]) == (ACME, "ADMIN"), issued)
    check("token do workspace dura 5 min", issued["exp"] - issued["iat"] == 300, issued)
    check("token de identidade não traz workspace", "workspace_id" not in claims(ana), claims(ana))
    check_status("token do workspace vale nele", 200, call("GET", f"{ACME_URL}/members", token))
    check_status("token do workspace não vale em outro", 403,
                 call("GET", f"{GATEWAY}/workspaces/{other_workspace}/members", token))
    check_status("URL em maiúsculas não contorna a regra", 403,
                 call("POST", f"{GATEWAY}/workspaces/{ACME.upper()}/access", ana_session.workspace_token(other_workspace)))

    denied = bob_session.enter(other_workspace)
    check("quem não é membro não troca o token", (denied[0], denied[1]["error"]) == (400, "access_denied"), denied)

    change_role(ana, ID["bob"], "VIEWER")
    check("papel novo vale na próxima troca", claims(bob_session.workspace_token(ACME))["role"] == "VIEWER")

    check_status("renovar o login", 200, ana_session.refresh())
    check_status("login renovado troca o token", 200, ana_session.enter(ACME))


def test_applications(ana_session, bob_session, beta):
    ana = ana_session.workspace_token(beta)
    url = f"{GATEWAY}/workspaces/{beta}/applications"

    def create(name="Checkout"):
        return call("POST", url, ana, {"name": name})

    def active_names():
        return [application["name"] for application in call("GET", url, ana)[1]]

    def read_consul(path):
        return call("GET", f"{CONSUL}/kv/feature-flags/{path}", headers={"X-Consul-Token": consul})

    def only_beta_is_visible():
        status, keys = read_consul("?keys")
        return status == 200 and all(key.startswith(f"feature-flags/{beta}/") for key in keys)

    created = check_status("ADMIN cria aplicação", 201, create())
    client_id, secret = created["clientId"], created["clientSecret"]
    check("lista não mostra o secret", "secret" not in str(call("GET", url, ana)[1]).lower())
    check_status("nome repetido dá 409", 409, create("checkout"))

    token = application_token(client_id, secret, "flags:read")
    consul = consul_login(token)
    check("aplicação entra no Consul sem o workspace ter flags", consul is not None)
    call("POST", f"{GATEWAY}/flags/flags", ana,
         {"flagName": "beta-flag", "serviceName": "checkout", "type": "BOOLEAN"})
    check("aplicação lê o próprio workspace",
          wait_for(lambda: read_consul(f"{beta}/checkout/staging/beta-flag?raw") == (200, {"enabled": False})))
    check_status("aplicação nova não lê flag de outro workspace", 403,
                 read_consul(f"{ACME}/order-service/staging/new-checkout?raw"))
    check("aplicação só enxerga o próprio workspace", only_beta_is_visible(), read_consul("?keys"))
    check_status("aplicação nova não altera flag", 403, call("DELETE", f"{GATEWAY}/flags/flags/beta-flag", token))
    check_status("aplicação não gerencia o workspace", 403, call("GET", url, token))

    acme_url = f"{ACME_URL}/applications"
    for role in ("VIEWER", "EDITOR"):
        change_role(ana_session.identity, ID["bob"], role)
        statuses = [call("POST", acme_url, bob_session.identity, {"name": "x"})[0],
                    call("GET", acme_url, bob_session.identity)[0]]
        check(f"{role} não gerencia aplicações", statuses == [403, 403], statuses)

    for who, caller in (("pessoa", ana), ("aplicação", token)):
        check_status(f"{who} não usa a rota interna do ms-auth", 403,
                     call("DELETE", f"{MS_AUTH}/internal/applications/{client_id}", caller))
        check_status(f"{who} não usa a rota interna das flags", 403,
                     call("PUT", f"{GATEWAY}/flags/internal/workspaces/{beta}/read-access", caller))

    renewed = check_status("gerar secret novo", 200, call("POST", f"{url}/{created['id']}/secret", ana))["clientSecret"]
    check("secret antigo deixa de valer", request_application_token(client_id, secret)[0] == 401)
    check("secret novo funciona", request_application_token(client_id, renewed)[0] == 200)

    for service in ("ms-feature-flags", "ms-auth"):
        with paused(service):
            check_status(f"sem {service}, criar dá 503", 503, create("Parcial"))
        check(f"sem {service}, nada fica cadastrado", active_names() == ["Checkout"], active_names())
    check("depois da falha, criar funciona", wait_for(lambda: create("Parcial")[0] == 201))

    check_status("revogar aplicação", 204, call("DELETE", f"{url}/{created['id']}", ana))
    check("aplicação revogada não obtém token", request_application_token(client_id, renewed)[0] == 401)
    check("aplicação revogada sai da lista", active_names() == ["Parcial"], active_names())
    check_status("nome de aplicação revogada volta a ficar livre", 201, create())


def test_removed_member(ana_session, bob_session):
    check_status("remover membro", 204, call("DELETE", f"{ACME_URL}/members/{ID['bob']}", ana_session.identity))
    denied = bob_session.enter(ACME)
    check("quem foi removido não troca o token", (denied[0], denied[1]["error"]) == (400, "access_denied"), denied)


def test_logout(session):
    check_status("logout revoga a renovação", 200, session.logout())
    check_status("logout impede a renovação", 400, session.refresh())
    check_status("logout impede a troca", 400, session.enter(ACME))


def test_flags(ana_session, bob_session, other_workspace):
    ana = ana_session.workspace_token(ACME)
    viewer = bob_session.workspace_token(ACME)
    application = application_token("order-service", environment.secret("ORDER_SERVICE_CLIENT_SECRET"), "flags:read")
    flags_url = f"{GATEWAY}/flags/flags"

    def consul_token():
        return consul_login(application)

    def flag_in_consul(workspace=ACME, environment="staging"):
        key = f"feature-flags/{workspace}/order-service/{environment}/new-checkout"
        return call("GET", f"{CONSUL}/kv/{key}?raw", headers={"X-Consul-Token": consul_token() or ""})

    check("workspace sem flags não dá acesso ao Consul", consul_token() is None)
    new_checkout = {"flagName": "new-checkout", "serviceName": "order-service", "type": "BOOLEAN"}
    check_status("aplicação não cria flag", 403, call("POST", flags_url, application, new_checkout))
    check_status("VIEWER não cria flag", 403, call("POST", flags_url, viewer, new_checkout))
    check_status("ADMIN cria flag", 201, call("POST", flags_url, ana, new_checkout))
    call("PATCH", f"{ACME_URL}/members/{ID['bob']}/role", ana, {"role": "EDITOR"})
    editor = bob_session.workspace_token(ACME)
    check("flag chega desligada ao Consul",
          wait_for(lambda: flag_in_consul() == (200, {"enabled": False})), flag_in_consul())
    check_status("EDITOR liga flag", 200, call("PATCH", f"{flags_url}/new-checkout", editor, {"enabled": True}))
    check("flag chega ligada ao Consul",
          wait_for(lambda: flag_in_consul() == (200, {"enabled": True})), flag_in_consul())

    def set_environment(environment, enabled, token=editor):
        return call("PUT", f"{flags_url}/new-checkout/environments/{environment}", token, {"enabled": enabled})

    def states_in_consul():
        return {environment: flag_in_consul(environment=environment)[1].get("enabled")
                for environment in ("dev", "staging", "prod")}

    check_status("EDITOR desliga a flag só em prod", 200, set_environment("prod", False))
    check("os outros ambientes continuam ligados", wait_for(
        lambda: states_in_consul() == {"dev": True, "staging": True, "prod": False}), states_in_consul())
    call("PATCH", f"{flags_url}/new-checkout", editor, {"enabled": False})
    check_status("EDITOR liga em dev com a chave geral desligada", 200, set_environment("dev", True))
    check("só dev fica ligado", wait_for(
        lambda: states_in_consul() == {"dev": True, "staging": False, "prod": False}), states_in_consul())
    check_status("ambiente desconhecido não é encontrado", 404, set_environment("prd", True))
    check_status("VIEWER não liga ambiente", 403, set_environment("prod", True, viewer))
    check_status("aplicação não liga ambiente", 403, set_environment("prod", True, application))
    check_status("aplicação não lê outro workspace", 403, flag_in_consul(workspace=other_workspace))
    check_status("aplicação não apaga flag", 403, call("DELETE", f"{flags_url}/new-checkout", application))
    check_status("VIEWER não altera flag", 403, call("PATCH", f"{flags_url}/new-checkout", viewer, {"enabled": False}))
    check_status("VIEWER vê as flags", 200, call("GET", flags_url, viewer))
    check_status("aplicação vê as flags", 200, call("GET", flags_url, application))
    check_status("pessoa sem workspace no token recebe 403", 403, call("GET", flags_url, ana_session.identity))


def test_audit(ana_session, beta):
    audit_url = f"{GATEWAY}/audit/events"
    ana = ana_session.workspace_token(ACME)
    other_workspace = ana_session.workspace_token(beta)

    def events(token, query="size=50"):
        return call("GET", f"{audit_url}?{query}", token)[1]["content"]

    def recorded_events(source):
        return len(events(ana, f"source={source}&size=50"))

    def actions(token, source):
        return Counter(event["action"] for event in events(token, f"source={source}&size=50"))

    expected_invites = Counter({"INVITED": 3, "RESENT": 1, "ACCEPTED": 1, "REVOKED": 1})
    check("auditoria registra cada convite uma vez",
          wait_for(lambda: actions(ana, "USER_INVITED") == expected_invites), actions(ana, "USER_INVITED"))
    accepted = events(ana, "source=USER_INVITED&action=ACCEPTED")[0]
    check("auditoria registra quem aceitou o convite",
          (accepted["actorId"], accepted["actorName"], accepted["resourceId"]) == (ID["bob"], "Bob Test", "bob@example.com"),
          accepted)

    expected_changes = Counter({"WORKSPACE_CREATED": 1, "APPLICATION_CREATED": 3,
                                "APPLICATION_SECRET_RENEWED": 1, "APPLICATION_REVOKED": 1})
    check("auditoria registra o workspace e as aplicações, sem o que falhou",
          wait_for(lambda: actions(other_workspace, "WORKSPACE_EVENT") == expected_changes),
          actions(other_workspace, "WORKSPACE_EVENT"))
    check("secret da aplicação não aparece na auditoria",
          "clientsecret" not in str(events(other_workspace, "source=WORKSPACE_EVENT")).lower())
    check("auditoria registra o membro removido", wait_for(lambda: [
        (event["actorId"], event["resourceId"]) for event in events(ana, "action=MEMBER_REMOVED")] == [(ID["ana"], ID["bob"])]))
    promoted = events(ana, "action=MEMBER_ROLE_CHANGED&sort=occurredAt,asc&size=1")[0]
    check("auditoria mostra o papel anterior e o novo",
          promoted["payload"]["details"] == {"previousRole": "VIEWER", "role": "EDITOR"}, promoted)
    check("auditoria registra quem revogou o convite", wait_for(lambda: any(
        event["action"] == "REVOKED" and event["resourceId"] == "carol@example.com" and event["actorId"] == ID["ana"]
        for event in events(ana, "source=USER_INVITED&action=REVOKED"))))
    check("auditoria registra as flags", wait_for(lambda: recorded_events("FLAG_EVENT") >= 2))

    def flag_history():
        return Counter((event["action"], event["payload"].get("environment"))
                       for event in events(ana, "source=FLAG_EVENT&resourceId=new-checkout&size=50"))

    expected_history = Counter([
        ("CREATED", None),
        ("ENABLED", "dev"), ("ENABLED", "staging"), ("ENABLED", "prod"),
        ("DISABLED", "prod"),
        ("DISABLED", "dev"), ("DISABLED", "staging"),
        ("ENABLED", "dev"),
    ])
    check("auditoria mostra cada ambiente ligado e desligado, uma vez",
          wait_for(lambda: flag_history() == expected_history), flag_history())
    check("eventos de flag trazem o correlator", all(
        event["correlator"] for event in events(ana, "source=FLAG_EVENT&size=50")))

    check("auditoria do outro workspace mostra a flag dele",
          wait_for(lambda: "beta-flag" in {event["resourceId"] for event in events(other_workspace)}))
    acme_ids = {event["id"] for event in events(ana)}
    beta_ids = {event["id"] for event in events(other_workspace)}
    check("auditoria não mistura workspaces", acme_ids and beta_ids and not acme_ids & beta_ids)
    event_id = next(iter(acme_ids))
    check_status("evento do próprio workspace é encontrado", 200, call("GET", f"{audit_url}/{event_id}", ana))
    check_status("evento de outro workspace não é encontrado", 404, call("GET", f"{audit_url}/{event_id}", other_workspace))
    check_status("auditoria recusa pessoa sem workspace no token", 403, call("GET", audit_url, ana_session.identity))
    application = application_token("order-service", environment.secret("ORDER_SERVICE_CLIENT_SECRET"), "flags:read")
    check_status("auditoria recusa aplicação", 403, call("GET", audit_url, application))


def test_kafka_outage(ana_session, beta):
    def ana():
        return ana_session.workspace_token(beta)

    def recorded(resource, action):
        status, body = call("GET", f"{GATEWAY}/audit/events?resourceId={resource}&action={action}", ana())
        return len(body["content"]) if status == 200 else None

    with paused("kafka"):
        check_status("sem Kafka, convidar funciona", 201, call(
            "POST", f"{GATEWAY}/workspaces/{beta}/invites", ana_session.identity,
            {"email": "carol@example.com", "role": "VIEWER"}))
        check_status("sem Kafka, criar aplicação funciona", 201, call(
            "POST", f"{GATEWAY}/workspaces/{beta}/applications", ana_session.identity, {"name": "Offline"}))
        check_status("sem Kafka, ligar flag funciona", 200, call(
            "PUT", f"{GATEWAY}/flags/flags/beta-flag/environments/dev", ana(), {"enabled": True}))
        check("sem Kafka, nada chega à auditoria", recorded("carol@example.com", "INVITED") == 0)

    def offline_applications():
        status, body = call("GET", f"{GATEWAY}/audit/events?action=APPLICATION_CREATED&size=50", ana())
        return [event for event in body["content"] if event["payload"]["details"]["name"] == "Offline"] if status == 200 else []

    def recorded_once():
        return (recorded("carol@example.com", "INVITED"), len(offline_applications()),
                recorded("beta-flag", "ENABLED")) == (1, 1, 1)

    check("com o Kafka de volta, cada evento aparece uma vez", wait_for(recorded_once, timeout=120))
    marker = {"flagName": "after-outage", "serviceName": "checkout", "type": "BOOLEAN"}
    call("POST", f"{GATEWAY}/flags/flags", ana(), marker)
    wait_for(lambda: recorded("after-outage", "CREATED") == 1)
    check("nada se repete depois", recorded_once())


def test_network(ana_session):
    published = environment.published_services()
    check("só o gateway, o BFF e o front têm porta aberta",
          published == ["api-gateway", "bff-dashboard", "front-dashboard"], published)
    ana = ana_session.identity
    closed = ["/auth/admin/clients", "/auth/users", "/internal/applications", "/oauth2/introspect", "/dashboard/test",
              "/login", "/default-ui.css", "/oauth2/authorize", "/connect/logout"]
    statuses = {path: call("GET", f"{GATEWAY}{path}", ana)[0] for path in closed}
    check("gateway não repassa rotas administrativas nem internas", set(statuses.values()) == {404}, statuses)
    check_status("administração de clients recusa senha pelo gateway", 401,
                 call("GET", f"{GATEWAY}/auth/admin/clients", headers={"Authorization": "Basic YWRtaW46YWRtaW4="}))
    check_status("workspaces da pessoa exigem login", 401, call("GET", f"{GATEWAY}/me/workspaces"))


def test_login_page_is_gone():
    html = {"Accept": "text/html"}
    for path in ("/login", "/oauth2/authorize?client_id=bff-dashboard&response_type=code&redirect_uri=http://evil.example/",
                 "/connect/logout"):
        check_status(f"ms-auth recusa {path.split('?')[0]}", 401, call("GET", f"{MS_AUTH}{path}", headers=html))


def test_dashboard():
    browser, stranger = Dashboard(), Dashboard()
    check_status("dashboard exige login", 401, browser.session())
    check_status("senha errada no dashboard dá 401", 401, browser.login("ana", "errada"))
    check("login no dashboard abre a sessão", check_status("login no dashboard", 200, browser.login("ana"))["user"]["id"] == ID["ana"])
    session = check_status("sessão do dashboard", 200, browser.session())
    check("sessão não mostra tokens", set(session) == {"user", "csrfToken"}, session)
    check_status("sessão não vale em outro navegador", 401, stranger.session())
    check_status("logout sem CSRF é recusado", 403, browser.logout(""))
    check_status("logout do dashboard", 204, browser.logout(session["csrfToken"]))
    check_status("logout encerra a sessão do dashboard", 401, browser.session())

    statuses = [stranger.login("carol", "errada")[0] for _ in range(5)]
    check("cinco senhas erradas dão 401", statuses == [401] * 5, statuses)
    check_status("depois disso a conta espera", 429, stranger.login("carol"))
    check_status("a espera não afeta outra pessoa", 200, stranger.login("ana"))

    with paused("ms-auth"):
        check_status("sem ms-auth, o login dá 503", 503, browser.login("ana"))
        check_status("sem ms-auth, a sessão aberta continua", 200, stranger.session())
    if environment.ISOLATES_BFF:
        check("BFF alcança o gateway", environment.bff_reaches())
        for address in ("ms-auth:9000", "ms-workspace-management:8082", "ms-feature-flags:8081", "ms-audit:8084",
                        "consul:8500"):
            check(f"BFF não alcança {address}", not environment.bff_reaches(f"http://{address}/"))


def test_dashboard_sessions():
    computer = Dashboard("Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0")
    phone, tablet, stranger = Dashboard(), Dashboard(), Dashboard()
    for browser, username in ((computer, "ana"), (phone, "ana"), (tablet, "ana"), (stranger, "bob")):
        browser.login(username)

    sessions = check_status("dashboard lista as sessões", 200, computer.call("GET", "/api/sessions"))
    check("a sessão atual vem primeiro, com o dispositivo",
          [(item["current"], item["browser"], item["system"]) for item in sessions]
          == [(True, "Firefox", "Linux"), (False, None, None), (False, None, None)], sessions)
    chosen = sessions[1]["id"]
    check_status("sessão de outra pessoa não é encerrada", 404, stranger.change("DELETE", f"/api/sessions/{chosen}"))
    check_status("dashboard encerra uma sessão", 204, computer.change("DELETE", f"/api/sessions/{chosen}"))
    check("só a sessão escolhida termina",
          sorted(browser.session()[0] for browser in (phone, tablet)) == [200, 401])
    check_status("dashboard encerra as outras sessões", 204, computer.change("DELETE", "/api/sessions/others"))
    statuses = [browser.session()[0] for browser in (computer, phone, tablet, stranger)]
    check("ficam a sessão atual e as de outras pessoas", statuses == [200, 401, 401, 200], statuses)


def test_dashboard_workspace():
    ana, bob, carol = Dashboard(), Dashboard(), Dashboard()
    for browser, username in ((ana, "ana"), (bob, "bob"), (carol, "carol")):
        browser.login(username)

    workspace = check_status("dashboard cria workspace", 201, ana.change(
        "POST", "/api/workspaces", {"name": "Gamma", "slug": "gamma"}))["id"]
    url = f"/api/workspaces/{workspace}"
    check_status("dashboard registra o acesso", 204, ana.change("POST", f"{url}/access"))
    check("dashboard abre o último workspace usado", ana.call("GET", "/api/workspaces")[1][0]["id"] == workspace)
    check_status("dashboard recusa quem não é membro", 403, carol.call("GET", f"{url}/flags"))

    invite = check_status("dashboard convida", 201, ana.change(
        "POST", f"{url}/invites", {"email": "bob@example.com", "role": "VIEWER"}))
    check("dashboard lista o convite",
          [item["id"] for item in ana.call("GET", f"{url}/invites")[1]] == [invite["id"]])
    token = environment.sql(WORKSPACE_DB, f"SELECT token FROM invites WHERE id = '{invite['id']}'")
    info = check_status("convite aparece sem login", 200,
                        Dashboard().call("POST", "/api/invites/info", {"token": token}))
    check("convite mostra o workspace e quem convidou",
          (info["workspaceName"], info["invitedBy"]) == ("Gamma", "Ana Test"), info)
    accepted = check_status("convidado aceita pelo dashboard", 200,
                            bob.change("POST", "/api/invites/accept", {"token": token}))
    check("aceite pelo dashboard devolve o workspace", accepted["workspaceId"] == workspace, accepted)
    check("dashboard lista os membros",
          {member["userId"] for member in ana.call("GET", f"{url}/members")[1]} == {ID["ana"], ID["bob"]})

    flag = {"flagName": "gamma-flag", "serviceName": "checkout"}
    check_status("VIEWER não cria flag pelo dashboard", 403, bob.change("POST", f"{url}/flags", flag))
    check_status("ADMIN cria flag pelo dashboard", 201, ana.change("POST", f"{url}/flags", flag))
    check_status("flag não nasce expirada", 400,
                 ana.change("POST", f"{url}/flags", {**flag, "flagName": "old-flag", "expiresAt": "2020-01-01"}))
    check_status("flag repetida dá 409 pelo dashboard", 409, ana.change("POST", f"{url}/flags", flag))
    states = check_status("dashboard liga só em dev", 200, ana.change(
        "PUT", f"{url}/flags/gamma-flag/environments/dev", {"enabled": True}))["environments"]
    check("os outros ambientes continuam desligados",
          [name for name, enabled in states.items() if enabled] == ["dev"], states)
    check_status("dashboard altera os dados da flag", 200, ana.change("PATCH", f"{url}/flags/gamma-flag", {"owner": "ana"}))
    check("VIEWER vê a flag pelo dashboard",
          [item["owner"] for item in bob.call("GET", f"{url}/flags?env=dev&q=gamma")[1]] == ["ana"])

    application = check_status("dashboard cria aplicação", 201, ana.change(
        "POST", f"{url}/applications", {"name": "Checkout"}))
    check("secret criado no dashboard funciona",
          request_application_token(application["clientId"], application["clientSecret"])[0] == 200)
    renewed = check_status("dashboard gera secret novo", 200, ana.change(
        "POST", f"{url}/applications/{application['id']}/secret"))
    check("secret novo é diferente", renewed["clientSecret"] != application["clientSecret"])
    check_status("dashboard revoga aplicação", 204, ana.change("DELETE", f"{url}/applications/{application['id']}"))

    def audited():
        return [event["action"] for event in ana.call("GET", f"{url}/audit-events?source=FLAG_EVENT")[1]["content"]]

    check("auditoria no dashboard mostra o mais recente primeiro",
          wait_for(lambda: audited() == ["UPDATED", "ENABLED", "CREATED"]), audited())
    event = ana.call("GET", f"{url}/audit-events?size=1")[1]["content"][0]
    check_status("dashboard abre um evento", 200, ana.call("GET", f"{url}/audit-events/{event['id']}"))

    check_status("dashboard muda o papel", 204, ana.change("PATCH", f"{url}/members/{ID['bob']}/role", {"role": "EDITOR"}))
    second = {"flagName": "bob-flag", "serviceName": "checkout"}
    check("papel novo vale em até 1 minuto",
          wait_for(lambda: bob.change("POST", f"{url}/flags", second)[0] == 201, timeout=70))
    check_status("dashboard apaga flag", 204, ana.change("DELETE", f"{url}/flags/bob-flag"))
    check_status("último ADMIN não sai pelo dashboard", 409, ana.change("DELETE", f"{url}/members/{ID['ana']}"))
    check_status("dashboard remove membro", 204, ana.change("DELETE", f"{url}/members/{ID['bob']}"))
    check_status("removido não vê mais os membros", 403, bob.call("GET", f"{url}/members"))
    check("removido perde as flags em até 1 minuto",
          wait_for(lambda: bob.call("GET", f"{url}/flags")[0] == 403, timeout=70))


def test_front():
    page = check_status("front entrega as telas em qualquer endereço", 200, call("GET", f"{FRONT}/login"))
    check("a tela é a do dashboard", 'id="root"' in page, page)
    browser = Dashboard(address=FRONT, origin=environment.PUBLIC_URL)
    check_status("login pelo front", 200, browser.login("ana"))
    session = check_status("sessão pelo front", 200, browser.session())
    check_status("logout pelo front", 204, browser.logout(session["csrfToken"]))
    check_status("front recusa login vindo de outro site", 403,
                 Dashboard(address=FRONT, origin="http://evil.example").login("ana"))
    if environment.ISOLATES_BFF:
        check("front alcança o BFF", environment.front_reaches("bff-dashboard:8094/health"))
        check("front não alcança o gateway", not environment.front_reaches("api-gateway:8091/actuator/health"))


def test_dashboard_registration():
    dave = Dashboard()
    person = {"username": "dave", "email": "dave@example.com", "password": PASSWORD, "fullName": "Dave Test"}
    check_status("cadastro pelo dashboard", 201, dave.call("POST", "/auth/register", person))
    check_status("cadastro não abre a sessão", 401, dave.session())
    check_status("cadastrado entra no dashboard", 200, dave.login("dave"))
    by_email = check_status("cadastrado entra com o e-mail", 200, Dashboard().login("Dave@example.com"))
    check("o e-mail leva à mesma conta", by_email["user"]["id"] == "dave", by_email)
    repeated = check_status("nome de usuário repetido dá 409", 409,
                            dave.call("POST", "/auth/register", {**person, "email": "other@example.com"}))
    check("cadastro repetido mostra o motivo", repeated["detail"] == "The username is already in use.", repeated)
    check_status("e-mail repetido dá 409", 409, dave.call("POST", "/auth/register", {**person, "username": "other"}))
    erin = {**person, "username": "erin", "email": "erin@example.com"}
    with ThreadPoolExecutor(5) as pool:
        statuses = sorted(pool.map(lambda _: Dashboard().call("POST", "/auth/register", erin)[0], range(5)))
    check("cadastros iguais ao mesmo tempo criam uma pessoa só", statuses == [201, 409, 409, 409, 409], statuses)


def test_registration_rate_limit(attempts=80):
    with ThreadPoolExecutor(20) as pool:
        statuses = list(pool.map(
            lambda attempt: call("POST", f"{GATEWAY}/auth/register", headers={
                "Authorization": f"Basic {attempt}", "X-Forwarded-For": f"203.0.113.{attempt}"})[0],
            range(attempts)))
    check("excesso de cadastros recebe 429, mesmo com endereço falso", 429 in statuses, statuses)


def main():
    create_users()
    create_acme_with_ana_as_admin()
    sessions = [UserSession(username) for username in ("ana", "bob", "carol")]
    ana_session, bob_session, _ = sessions
    ana, bob, carol = (session.identity for session in sessions)
    check("o token identifica a pessoa pelo UUID", [claims(token)["sub"] for token in (ana, bob, carol)]
          == [ID["ana"], ID["bob"], ID["carol"]], [claims(token)["sub"] for token in (ana, bob, carol)])
    check("a troca por workspace mantém o UUID", claims(ana_session.workspace_token(ACME))["sub"] == ID["ana"])

    beta = test_workspaces(ana, bob)
    test_expired_invite_is_renewed(ana, bob, carol)
    test_revoked_invite(ana, carol)
    test_roles(ana, bob)
    test_admins_demoting_each_other(ana, bob)
    test_workspace_tokens(ana_session, bob_session, beta)
    test_flags(ana_session, bob_session, beta)
    test_applications(ana_session, bob_session, beta)
    test_removed_member(ana_session, bob_session)
    test_audit(ana_session, beta)
    test_kafka_outage(ana_session, beta)
    test_invite_email_queue(ana_session)
    test_network(ana_session)
    test_logout(UserSession("ana"))
    test_login_page_is_gone()
    test_dashboard_sessions()
    test_dashboard_workspace()
    test_dashboard()
    test_front()
    test_dashboard_registration()
    test_registration_rate_limit()

    print(f"\n{results.count(True)} ok, {results.count(False)} falhas")
    sys.exit(not all(results))


if __name__ == "__main__":
    main()

import base64
import hashlib
import http.cookiejar
import json
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "docker-compose.e2e.yml"
GATEWAY = "http://localhost:8090"


def compose(*args):
    return subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def inside_network(service, port):
    address = subprocess.run(
        ["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", compose("ps", "-q", service)],
        check=True, capture_output=True, text=True).stdout.strip()
    return f"http://{address}:{port}"


MS_AUTH = inside_network("ms-auth", 9000)
WORKSPACE_SERVICE = inside_network("ms-workspace-management", 8082) + "/users/v1"
CONSUL = inside_network("consul", 8500) + "/v1"
MAILPIT = inside_network("mailpit", 8025) + "/api/v1"
CALLBACK = "http://app.switchboard.io/callback"
HOME = "http://app.switchboard.io/"
PASSWORD = "password-123"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def call(method, url, token=None, body=None, headers=None):
    headers = dict(headers or {})
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data, headers, method=method)
    try:
        response = urllib.request.urlopen(request, timeout=30)
    except urllib.error.HTTPError as error:
        response = error
    text = response.read().decode()
    try:
        return response.status, json.loads(text) if text else None
    except ValueError:
        return response.status, text


def basic(client_id, secret):
    return {"Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()}


def auth_call(path, params, headers, server=GATEWAY):
    request = urllib.request.Request(f"{server}{path}", urlencode(params).encode(), headers)
    try:
        response = urllib.request.urlopen(request, timeout=30)
    except urllib.error.HTTPError as error:
        response = error
    text = response.read().decode()
    return response.status, json.loads(text) if text else None


BFF = basic("bff-dashboard", "bff-dashboard-secret")


class UserSession:
    def __init__(self, username):
        cookies = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.browser = urllib.request.build_opener(NoRedirect, cookies)
        verifier = secrets.token_urlsafe(48)
        code = self._authorization_code(username, verifier)
        tokens = auth_call("/oauth2/token", {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        }, BFF)[1]
        self.identity = tokens["access_token"]
        self.refresh_token = tokens["refresh_token"]
        self.id_token = tokens["id_token"]

    def enter(self, workspace):
        return auth_call("/oauth2/token", {
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": self.identity,
            "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "audience": workspace,
        }, BFF)

    def workspace_token(self, workspace):
        return self.enter(workspace)[1]["access_token"]

    def refresh(self):
        status, tokens = auth_call("/oauth2/token", {
            "grant_type": "refresh_token", "refresh_token": self.refresh_token}, BFF)
        if status == 200:
            self.identity = tokens["access_token"]
            self.refresh_token = tokens["refresh_token"]
            self.id_token = tokens["id_token"]
        return status, tokens

    def logout(self):
        auth_call("/oauth2/revoke", {"token": self.refresh_token}, BFF)
        return self._visit(f"{GATEWAY}/connect/logout?" + urlencode({
            "id_token_hint": self.id_token,
            "client_id": "bff-dashboard",
            "post_logout_redirect_uri": HOME,
        }))[0]

    def is_logged_in(self):
        return self._authorize("any-verifier-with-at-least-forty-three-characters").startswith(CALLBACK)

    def _visit(self, url, form=None):
        data = urlencode(form).encode() if form else None
        try:
            response = self.browser.open(urllib.request.Request(url, data, {"Accept": "text/html"}), timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        location = response.headers.get("Location")
        if location and not location.startswith(("/", GATEWAY, CALLBACK, HOME)):
            raise AssertionError(f"redirecionou para fora do gateway: {location}")
        return location, response.read().decode()

    def _authorize(self, verifier):
        digest = hashlib.sha256(verifier.encode()).digest()
        return self._visit(f"{GATEWAY}/oauth2/authorize?" + urlencode({
            "response_type": "code",
            "client_id": "bff-dashboard",
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }))[0]

    def _authorization_code(self, username, verifier):
        self._authorize(verifier)
        _, login_page = self._visit(f"{GATEWAY}/login")
        csrf = re.search(r'name="_csrf"[^>]*value="([^"]+)"', login_page).group(1)
        location, _ = self._visit(f"{GATEWAY}/login", {"username": username, "password": PASSWORD, "_csrf": csrf})
        while location and not location.startswith(CALLBACK):
            location, _ = self._visit(urljoin(GATEWAY, location))
        return parse_qs(urlparse(location).query)["code"][0]


def claims(token):
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def application_token(client_id, secret, scope):
    return request_application_token(client_id, secret, scope)[1]["access_token"]


def request_application_token(client_id, secret, scope="flags:read"):
    return auth_call("/oauth2/token", {"grant_type": "client_credentials", "scope": scope},
                     basic(client_id, secret), server=MS_AUTH)


def consul_login(token):
    status, body = call("POST", f"{CONSUL}/acl/login", body={"AuthMethod": "ms-auth", "BearerToken": token})
    return body["SecretID"] if status == 200 else None


@contextmanager
def paused(service):
    compose("pause", service)
    try:
        yield
    finally:
        compose("unpause", service)


def sql(database, query):
    return compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", database, "-tAc", query)


def published_services():
    services = map(json.loads, compose("ps", "--format", "json").splitlines())
    return sorted(service["Service"] for service in services
                  if any(port["PublishedPort"] for port in service["Publishers"] or []))


def wait_for(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not (result := condition()) and time.monotonic() < deadline:
        time.sleep(0.5)
    return result

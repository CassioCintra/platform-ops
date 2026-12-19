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
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "docker-compose.e2e.yml"
AUTH = "http://localhost:9000"
GATEWAY = "http://localhost:8090"
WORKSPACE_SERVICE = "http://localhost:8082/users/v1"
CONSUL = "http://localhost:8500/v1"
MAILPIT = "http://localhost:18025/api/v1"
CALLBACK = "http://app.switchboard.io/callback"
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


def request_token(params, headers=None):
    request = urllib.request.Request(f"{AUTH}/oauth2/token", urlencode(params).encode(), headers or {})
    return json.load(urllib.request.urlopen(request, timeout=30))["access_token"]


def user_token(username):
    cookies = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    browser = urllib.request.build_opener(NoRedirect, cookies)

    def visit(url, form=None):
        data = urlencode(form).encode() if form else None
        try:
            response = browser.open(urllib.request.Request(url, data, {"Accept": "text/html"}), timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        return response.headers.get("Location"), response.read().decode()

    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    visit(f"{AUTH}/oauth2/authorize?" + urlencode({
        "response_type": "code",
        "client_id": "dashboard-frontend",
        "redirect_uri": CALLBACK,
        "scope": "openid profile email",
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }))
    _, login_page = visit(f"{AUTH}/login")
    csrf = re.search(r'name="_csrf"[^>]*value="([^"]+)"', login_page).group(1)
    location, _ = visit(f"{AUTH}/login", {"username": username, "password": PASSWORD, "_csrf": csrf})
    while location and not location.startswith(CALLBACK):
        location, _ = visit(urljoin(AUTH, location))

    return request_token({
        "grant_type": "authorization_code",
        "code": parse_qs(urlparse(location).query)["code"][0],
        "redirect_uri": CALLBACK,
        "client_id": "dashboard-frontend",
        "code_verifier": verifier,
    })


def application_token(client_id, secret, scope):
    credentials = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    return request_token(
        {"grant_type": "client_credentials", "scope": scope},
        {"Authorization": f"Basic {credentials}"},
    )


def sql(database, query):
    return subprocess.check_output(
        ["docker", "compose", "-f", COMPOSE_FILE, "exec", "-T", "postgres",
         "psql", "-U", "postgres", "-d", database, "-tAc", query],
        text=True,
    ).strip()


def wait_for(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not (result := condition()) and time.monotonic() < deadline:
        time.sleep(0.5)
    return result

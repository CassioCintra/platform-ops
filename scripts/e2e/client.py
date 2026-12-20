import base64
import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from urllib.parse import urlencode

import environments

environment = environments.current()
GATEWAY = environment.address("api-gateway", 8090)
DASHBOARD = environment.address("bff-dashboard", 3000)
FRONT = environment.address("front-dashboard", 8080)
MS_AUTH = environment.address("ms-auth", 9000)
WORKSPACE_SERVICE = environment.address("ms-workspace-management", 8082) + "/users/v1"
CONSUL = environment.address("consul", 8500) + "/v1"
MAILPIT = environment.address("mailpit", 8025) + "/api/v1"
PASSWORD = "password-123"


def call(method, url, token=None, body=None, headers=None, opener=urllib.request.build_opener()):
    headers = dict(headers or {})
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data, headers, method=method)
    try:
        response = opener.open(request, timeout=30)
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


BFF = basic("bff-dashboard", environment.secret("BFF_DASHBOARD_CLIENT_SECRET"))


class UserSession:
    def __init__(self, username):
        tokens = auth_call("/oauth2/token", {
            "grant_type": "urn:switchboard:params:oauth:grant-type:password",
            "username": username,
            "password": PASSWORD,
        }, BFF)[1]
        self.identity = tokens["access_token"]
        self.refresh_token = tokens["refresh_token"]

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
        return status, tokens

    def logout(self):
        return auth_call("/oauth2/revoke", {"token": self.refresh_token}, BFF)


class Dashboard:
    def __init__(self, user_agent="e2e", address=DASHBOARD, origin=None):
        self.address = address
        cookies = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.browser = urllib.request.build_opener(cookies)
        self.browser.addheaders = [("User-Agent", user_agent)] + ([("Origin", origin)] if origin else [])

    def call(self, method, path, body=None, headers=None):
        return call(method, f"{self.address}{path}", body=body, headers=headers, opener=self.browser)

    def login(self, username, password=PASSWORD):
        return self.call("POST", "/auth/login", {"username": username, "password": password})

    def session(self):
        return self.call("GET", "/api/session")

    def change(self, method, path, body=None):
        csrf_token = self.session()[1]["csrfToken"]
        return self.call(method, path, body, {"X-CSRF-Token": csrf_token})

    def logout(self, csrf_token):
        return self.call("POST", "/auth/logout", headers={"X-CSRF-Token": csrf_token})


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
    environment.stop(service)
    try:
        yield
    finally:
        environment.resume(service)


def wait_for(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not (result := condition()) and time.monotonic() < deadline:
        time.sleep(0.5)
    return result

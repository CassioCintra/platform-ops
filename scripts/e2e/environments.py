import atexit
import base64
import json
import os
import re
import subprocess
from pathlib import Path


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


class Compose:
    ISOLATES_BFF = False
    PUBLIC_URL = "http://localhost:8096"
    FILE = Path(__file__).resolve().parents[2] / "docker-compose.e2e.yml"
    SECRETS = {
        "BFF_DASHBOARD_CLIENT_SECRET": "bff-dashboard-secret",
        "ORDER_SERVICE_CLIENT_SECRET": "order-service-secret",
    }

    def _compose(self, *args):
        return run("docker", "compose", "-f", self.FILE, *args)

    def address(self, service, port):
        if service == "api-gateway":
            return f"http://localhost:{port}"
        container = self._compose("ps", "-q", service)
        ip = run("docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", container)
        return f"http://{ip}:{port}"

    def secret(self, name):
        return self.SECRETS[name]

    def stop(self, service):
        self._compose("pause", service)

    def resume(self, service):
        self._compose("unpause", service)

    def sql(self, database, query):
        return self._compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", database, "-tAc", query)

    def published_services(self):
        services = map(json.loads, self._compose("ps", "--format", "json").splitlines())
        return sorted(service["Service"] for service in services
                      if any(port["PublishedPort"] for port in service["Publishers"] or []))


class Cluster:
    ISOLATES_BFF = True
    PUBLIC_URL = "http://localhost:8097"
    SERVICE_PORTS = {"api-gateway": 8091, "bff-dashboard": 8094, "front-dashboard": 8097}
    INFRASTRUCTURE = {"postgres", "kafka", "redis", "consul", "mailpit"}
    STATEFUL = {"postgres", "kafka", "consul"}

    def __init__(self, namespace):
        self.namespace = namespace
        self.kubectl = self._kubectl(namespace)
        self.forwards = {}
        atexit.register(self._close_forwards)

    @staticmethod
    def _kubectl(namespace):
        return ["kubectl", "--context", "k3d-switchboard", "-n", namespace]

    def _kubectl_for(self, service):
        return self._kubectl(f"{self.namespace}-infra") if service in self.INFRASTRUCTURE else self.kubectl

    def _workload(self, service):
        return f"{'statefulset' if service in self.STATEFUL else 'deployment'}/{service}"

    def _close_forwards(self):
        for process, _, _ in self.forwards.values():
            process.terminate()

    def _forward(self, service, port, local_port=""):
        process = subprocess.Popen([*self._kubectl_for(service), "port-forward", f"svc/{service}", f"{local_port}:{port}"],
                                   stdout=subprocess.PIPE, text=True)
        local_port = re.search(r"127\.0\.0\.1:(\d+)", process.stdout.readline()).group(1)
        self.forwards[service] = (process, port, local_port)
        return local_port

    def address(self, service, port):
        return f"http://localhost:{self._forward(service, self.SERVICE_PORTS.get(service, port))}"

    def secret(self, name):
        return base64.b64decode(run(*self.kubectl, "get", "secret", "switchboard", "-o", f"jsonpath={{.data.{name}}}")).decode()

    def stop(self, service):
        run(*self._kubectl_for(service), "scale", self._workload(service), "--replicas=0")
        run(*self._kubectl_for(service), "wait", "--for=delete", "pod", "-l", f"app={service}", "--timeout=60s")

    def resume(self, service):
        run(*self._kubectl_for(service), "scale", self._workload(service), "--replicas=1")
        run(*self._kubectl_for(service), "rollout", "status", self._workload(service), "--timeout=180s")
        if service in self.forwards:
            process, port, local_port = self.forwards[service]
            process.terminate()
            process.wait()
            self._forward(service, port, local_port)

    def bff_reaches(self, url=None):
        target = f"'{url}'" if url else "process.env.GATEWAY_URL + '/actuator/health'"
        script = f"fetch({target}, {{signal: AbortSignal.timeout(5000)}}).then(() => console.log('yes'), () => console.log('no'))"
        return run(*self.kubectl, "exec", "deployment/bff-dashboard", "--", "node", "-e", script) == "yes"

    def front_reaches(self, address):
        command = f"wget -q -T 5 -O /dev/null http://{address} && echo yes || echo no"
        return run(*self.kubectl, "exec", "deployment/front-dashboard", "--", "sh", "-c", command) == "yes"

    def sql(self, database, query):
        return run(*self._kubectl_for("postgres"), "exec", "postgres-0", "--", "psql", "-U", "postgres", "-d", database, "-tAc", query)

    def published_services(self):
        services = [service for kubectl in (self.kubectl, self._kubectl_for("postgres"))
                    for service in json.loads(run(*kubectl, "get", "services", "-o", "json"))["items"]]
        return sorted(service["metadata"]["name"] for service in services if service["spec"]["type"] != "ClusterIP")


def current():
    namespace = os.environ.get("E2E_NAMESPACE")
    return Cluster(namespace) if namespace else Compose()

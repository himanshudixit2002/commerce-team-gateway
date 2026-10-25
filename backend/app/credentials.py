import asyncio
import os
from pathlib import Path


class FileCredentialStore:
    """Private local-development files. Kubernetes deployments use native Secrets."""

    def __init__(self, directory: str):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, name):
        if not name or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in name):
            raise ValueError("Invalid Secret reference")
        return self.directory / name

    async def put(self, name: str, value: str):
        path = self.path(name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(value)

    async def get(self, name: str) -> str:
        return self.path(name).read_text()

    async def delete(self, name: str):
        self.path(name).unlink(missing_ok=True)


class KubernetesCredentialStore:
    def __init__(self, namespace: str):
        from kubernetes import client, config
        config.load_incluster_config()
        self.api = client.CoreV1Api()
        self.namespace = namespace

    async def put(self, name: str, value: str):
        from kubernetes import client
        secret = client.V1Secret(metadata=client.V1ObjectMeta(name=name, labels={"app.kubernetes.io/managed-by": "commerce-gateway"}),
                                 string_data={"credential": value}, type="Opaque")
        await asyncio.to_thread(self.api.create_namespaced_secret, self.namespace, secret)

    async def get(self, name: str) -> str:
        import base64
        secret = await asyncio.to_thread(self.api.read_namespaced_secret, name, self.namespace)
        return base64.b64decode(secret.data["credential"]).decode()

    async def delete(self, name: str):
        from kubernetes.client.exceptions import ApiException
        try:
            await asyncio.to_thread(self.api.delete_namespaced_secret, name, self.namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise


def credential_store(settings):
    if settings.credential_store == "kubernetes":
        return KubernetesCredentialStore(settings.credential_namespace)
    if settings.credential_store == "file":
        return FileCredentialStore(settings.credential_directory)
    raise RuntimeError("CREDENTIAL_STORE must be file or kubernetes")

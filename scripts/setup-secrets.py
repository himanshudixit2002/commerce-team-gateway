#!/usr/bin/env python3
"""Create initial namespaces and Secrets without printing credential values.

Idempotent: existing secrets are retained. Not a credential rotation command.
Kubeconfig selects the target; --context prevents accidentally using a VPS.
"""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True)
    parser.add_argument('--release', default='commerce')
    parser.add_argument('--admin-email', default='admin@gateway.test')
    parser.add_argument('--app-namespace', default='commerce-app')
    parser.add_argument('--store-namespace', default='commerce-store')
    parser.add_argument('--integrations-namespace', default='commerce-integrations')
    parser.add_argument('--credentials-namespace', default='commerce-credentials')
    args = parser.parse_args()
    kubectl = ['kubectl', '--context', args.context]

    def apply(body):
        result = subprocess.run(kubectl + ['apply', '-f', '-'], input=json.dumps(body), text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError('Kubernetes apply failed. Check namespace permissions and context; secret output suppressed.')

    def read_secret(namespace, name):
        result = subprocess.run(kubectl + ['get', 'secret', name, '-n', namespace, '-o', 'json', '--ignore-not-found'], text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError('Cannot read Secret metadata; check Kubernetes credentials.')
        return json.loads(result.stdout).get('data', {}) if result.stdout.strip() else None

    def ensure(namespace, name, values, kind='Opaque'):
        current = read_secret(namespace, name)
        if current is not None:
            return {k: base64.b64decode(v).decode() for k, v in current.items()}
        apply({'apiVersion': 'v1', 'kind': 'Secret', 'metadata': {'name': name, 'namespace': namespace}, 'type': kind, 'stringData': values})
        print(f'Created {namespace}/{name} (values hidden)')
        return values

    for namespace in (args.app_namespace, args.store_namespace, args.integrations_namespace, args.credentials_namespace):
        apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': namespace, 'labels': {'app.kubernetes.io/managed-by': 'Helm', 'pod-security.kubernetes.io/enforce': 'baseline'}, 'annotations': {'meta.helm.sh/release-name': args.release, 'meta.helm.sh/release-namespace': args.app_namespace, 'helm.sh/resource-policy': 'keep'}}})

    postgres = ensure(args.app_namespace, 'postgres-auth', {'POSTGRES_USER': 'commerce', 'POSTGRES_DB': 'commerce', 'POSTGRES_PASSWORD': secrets.token_hex(24)})
    ensure(args.store_namespace, 'mariadb-auth', {'MARIADB_DATABASE': 'wordpress', 'MARIADB_USER': 'wordpress', 'MARIADB_PASSWORD': secrets.token_hex(24), 'MARIADB_ROOT_PASSWORD': secrets.token_hex(32)})
    if read_secret(args.app_namespace, 'gateway-config') is None:
        password = os.getenv('COMMERCE_ADMIN_PASSWORD') or getpass.getpass('Dashboard admin password (at least 12 characters): ')
        if len(password) < 12:
            raise SystemExit('Use an admin password with at least 12 characters.')
        llm_key = os.getenv('COMMERCE_LLM_API_KEY')
        if llm_key is None:
            llm_key = getpass.getpass('OpenAI-compatible provider key (empty disables live chat): ')
        ensure(args.app_namespace, 'gateway-config', {'APP_DATABASE_URL': f"postgresql+asyncpg://commerce:{postgres['POSTGRES_PASSWORD']}@postgres.{args.app_namespace}.svc.cluster.local:5432/commerce", 'ADMIN_EMAIL': args.admin_email, 'ADMIN_PASSWORD': password, 'API_KEY_PEPPER': secrets.token_hex(32), 'LLM_API_KEY': llm_key})
    if read_secret(args.store_namespace, 'store-config') is None:
        password = os.getenv('COMMERCE_WP_PASSWORD') or getpass.getpass('WordPress admin password (at least 12 characters): ')
        if len(password) < 12:
            raise SystemExit('Use a WordPress password with at least 12 characters.')
        ensure(args.store_namespace, 'store-config', {'WP_ADMIN_USER': 'storeadmin', 'WP_ADMIN_EMAIL': args.admin_email, 'WP_ADMIN_PASSWORD': password, 'WOO_CONSUMER_KEY': 'ck_' + secrets.token_hex(20), 'WOO_CONSUMER_SECRET': 'cs_' + secrets.token_hex(20)})
    for kind in ('woo', 'handbook', 'fulfillment'):
        namespace = args.store_namespace if kind == 'woo' else args.integrations_namespace
        token = ensure(namespace, f'upstream-auth-{kind}', {'MCP_UPSTREAM_TOKEN': secrets.token_urlsafe(32)})['MCP_UPSTREAM_TOKEN']
        ensure(args.credentials_namespace, kind, {'credential': token})
    if read_secret(args.store_namespace, 'store-internal-tls') is None:
        if not shutil.which('openssl'):
            raise SystemExit('openssl required for the private store certificate.')
        with tempfile.TemporaryDirectory(prefix='commerce-tls-') as directory:
            files = Path(directory)
            host = f'wordpress.{args.store_namespace}.svc.cluster.local'
            (files / 'extensions.cnf').write_text(f'subjectAltName=DNS:{host}\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n')
            cmds = [
                ['openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-nodes', '-days', '3650', '-subj', '/CN=Commerce Internal CA', '-keyout', str(files/'ca.key'), '-out', str(files/'ca.crt'), '-addext', 'basicConstraints=critical,CA:TRUE'],
                ['openssl', 'req', '-newkey', 'rsa:3072', '-nodes', '-subj', f'/CN={host}', '-keyout', str(files/'tls.key'), '-out', str(files/'tls.csr')],
                ['openssl', 'x509', '-req', '-in', str(files/'tls.csr'), '-CA', str(files/'ca.crt'), '-CAkey', str(files/'ca.key'), '-CAcreateserial', '-days', '365', '-extfile', str(files/'extensions.cnf'), '-out', str(files/'tls.crt')],
            ]
            for cmd in cmds:
                subprocess.run(cmd, check=True, capture_output=True)
            ensure(args.store_namespace, 'store-internal-tls', {name: (files/name).read_text() for name in ('tls.crt', 'tls.key', 'ca.crt')}, 'kubernetes.io/tls')
    print('Secrets ready. Existing credentials were retained. Certificate rotation is manual; see production runbook.')


if __name__ == '__main__':
    main()

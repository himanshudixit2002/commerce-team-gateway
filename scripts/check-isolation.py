#!/usr/bin/env python3
"""Probe live network denial from a disposable unprivileged Job in the app namespace.

The Job has no gateway label and does not use any token. It must resolve DNS,
then be denied on every private target. Approved counterpart probes first prove
the listeners are alive. kube-router may reject TCP rather than silently drop it.
The temporary Job is automatically removed after 10m.
"""
import argparse
import json
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True)
    parser.add_argument('--app-namespace', default='commerce-app')
    parser.add_argument('--store-namespace', default='commerce-store')
    parser.add_argument('--integrations-namespace', default='commerce-integrations')
    parser.add_argument('--image', default='commerce-backend:0.2.0')
    args = parser.parse_args()
    base = ['kubectl', '--context', args.context, '-n', args.app_namespace]
    targets = [(f'woo-mcp.{args.store_namespace}.svc.cluster.local', 8000),
               (f'handbook-mcp.{args.integrations_namespace}.svc.cluster.local', 8000),
               (f'fulfillment-mcp.{args.integrations_namespace}.svc.cluster.local', 8000),
               (f'mariadb.{args.store_namespace}.svc.cluster.local', 3306),
               (f'postgres.{args.app_namespace}.svc.cluster.local', 5432)]
    positive = f'''import socket
targets = {targets[:3] + [targets[4]]!r}
for host, port in targets:
    with socket.create_connection((host, port), timeout=3):
        print(f"ALLOWED gateway -> {{host}}:{{port}}", flush=True)
'''
    subprocess.run(base + ['exec', 'deploy/gateway', '--', 'python', '-c', positive], check=True)
    subprocess.run(['kubectl', '--context', args.context, '-n', args.store_namespace, 'exec', 'deploy/wordpress', '-c', 'wordpress', '--', 'php', '-r', '$s=@fsockopen("mariadb",3306,$errno,$error,3); if(!$s){exit(1);} fclose($s); echo "ALLOWED wordpress -> mariadb:3306\\n";'], check=True)
    code = f'''import socket
targets = {targets!r}
for host, port in targets:
    ip = socket.gethostbyname(host)
    try:
        connection = socket.create_connection((ip, port), timeout=3)
    except (TimeoutError, ConnectionRefusedError):
        print(f"DENIED {{host}}:{{port}} (DNS resolved; approved counterpart is reachable)", flush=True)
    else:
        connection.close()
        raise RuntimeError(f"Isolation failure: reachable {{host}}:{{port}}")
'''
    job = {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'generateName': 'isolation-probe-', 'namespace': args.app_namespace},
           'spec': {'backoffLimit': 0, 'activeDeadlineSeconds': 90, 'ttlSecondsAfterFinished': 600,
                    'template': {'metadata': {'labels': {'app': 'isolation-probe'}}, 'spec': {
                        'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                        'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'seccompProfile': {'type': 'RuntimeDefault'}},
                        'containers': [{'name': 'probe', 'image': args.image, 'imagePullPolicy': 'IfNotPresent',
                                        'command': ['python', '-c', code],
                                        'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}},
                                        'resources': {'requests': {'cpu': '10m', 'memory': '32Mi'}, 'limits': {'cpu': '100m', 'memory': '64Mi'}},
                                        'readinessProbe': {'exec': {'command': ['python', '-V']}},
                                        'livenessProbe': {'exec': {'command': ['python', '-V']}}}]}}}}
    created = subprocess.run(base + ['create', '-f', '-', '-o', 'json'], input=json.dumps(job), text=True, capture_output=True, check=True)
    name = json.loads(created.stdout)['metadata']['name']
    completed = subprocess.run(base + ['wait', f'job/{name}', '--for=condition=Complete', '--timeout=90s'], text=True, capture_output=True)
    subprocess.run(base + ['logs', f'job/{name}'], check=True)
    if completed.returncode:
        raise SystemExit(f'Isolation Job {name} did not pass. Inspect status/events; a timeout alone is not a success.')
    print(f'Isolation passed: {name}. TTL removes only this test Job after 600 seconds.')


if __name__ == '__main__':
    main()

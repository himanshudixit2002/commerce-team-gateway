#!/usr/bin/env python3
"""Check meaningful deployment invariants in rendered Helm manifests."""
import sys
import ipaddress
import json
from pathlib import Path
import yaml

for filename in sys.argv[1:]:
    resources = [r for r in yaml.safe_load_all(Path(filename).read_text()) if r]
    deployments = [r for r in resources if r['kind'] in ('Deployment', 'StatefulSet', 'Job')]
    for resource in deployments:
        for container in resource['spec']['template']['spec']['containers']:
            assert {'readinessProbe', 'livenessProbe', 'resources'} <= container.keys(), (resource['metadata']['name'], container['name'])
            assert {'requests', 'limits'} <= container['resources'].keys()
    upstreams = {f'{kind}-mcp' for kind in ('woo', 'handbook', 'fulfillment')}
    for resource in resources:
        if resource['kind'] == 'NetworkPolicy':
            for direction in ('ingress', 'egress'):
                peer_key = 'from' if direction == 'ingress' else 'to'
                for rule in resource['spec'].get(direction, []):
                    for peer in rule.get(peer_key, []):
                        if 'ipBlock' in peer:
                            ipaddress.ip_network(peer['ipBlock']['cidr'])
                            for excluded in peer['ipBlock'].get('except', []):
                                ipaddress.ip_network(excluded)
        if resource['kind'] == 'Service' and resource['metadata']['name'] in upstreams:
            assert resource['spec'].get('type', 'ClusterIP') == 'ClusterIP'
        if resource['kind'] == 'Ingress':
            for rule in resource['spec']['rules']:
                assert not any(p['backend']['service']['name'] in upstreams for p in rule['http']['paths'])
    assert len([r for r in resources if r['kind'] == 'NetworkPolicy' and r['metadata']['name'] == 'default-deny']) == 4
    assert len([r for r in resources if r['kind'] == 'PersistentVolumeClaim']) == 1
    assert len([r for r in resources if r['kind'] == 'StatefulSet' and r['spec'].get('volumeClaimTemplates')]) == 2
    role = next(r for r in resources if r['kind'] == 'Role')
    assert role['rules'][0]['resources'] == ['secrets']
    assert 'list' not in role['rules'][0]['verbs'] and '*' not in role['rules'][0]['verbs']
    gateway = next(r for r in resources if r['kind'] == 'Deployment' and r['metadata']['name'] == 'gateway')
    environment = {e['name']: e.get('value') for e in gateway['spec']['template']['spec']['containers'][0]['env']}
    approved = json.loads(environment['ALLOWED_UPSTREAM_ENDPOINTS'])
    defaults = json.loads(environment['DEFAULT_SERVERS'])
    assert isinstance(approved, list) and len(approved) == len(set(approved))
    assert all(server['url'] in approved for server in defaults), 'A builtin registry URL is not approved'
    if filename.endswith('approved-source.yaml'):
        assert 'https://reporting.merchant.example:8443/tools/stream' in approved
        policy = next(r for r in resources if r['kind'] == 'NetworkPolicy' and r['metadata']['name'] == 'gateway')
        custom = [rule for rule in policy['spec']['egress'] if {'port': 8443, 'protocol': 'TCP'} in rule.get('ports', [])]
        assert len(custom) == 1 and custom[0]['to'] == [{'ipBlock': {'cidr': '198.51.100.20/32'}}]
    print(f'{filename}: {len(resources)} resources; probes, resources, storage, private services, CIDRs and RBAC checked')

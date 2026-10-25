#!/usr/bin/env python3
"""Privately configure only LLM_API_KEY in the existing gateway Secret.

The provider/model are nonsecret Helm values. This helper patches the key via
stdin, never command arguments, and restarts only the known gateway Deployment.
"""
import argparse
import getpass
import json
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True)
    parser.add_argument('--namespace', default='commerce-app')
    parser.add_argument('--disable', action='store_true', help='Clear the provider key and disable live chat')
    args = parser.parse_args()
    key = '' if args.disable else getpass.getpass('OpenAI-compatible provider API key (hidden): ').strip()
    if not args.disable and (not key or '\n' in key or '\r' in key):
        raise SystemExit('A nonempty single-line key is required; use --disable to clear it.')
    base = ['kubectl', '--context', args.context, '-n', args.namespace]
    patched = subprocess.run(base + ['patch', 'secret', 'gateway-config', '--type=merge', '--patch-file=-'],
                             input=json.dumps({'stringData': {'LLM_API_KEY': key}}), text=True, capture_output=True)
    if patched.returncode:
        raise SystemExit('Provider key update failed; check the existing Secret, context/namespace and patch permissions. Credential output suppressed.')
    restarted = subprocess.run(base + ['rollout', 'restart', 'deployment/gateway'], text=True, capture_output=True)
    if restarted.returncode:
        raise SystemExit('Secret updated, but gateway restart failed. Check Deployment permissions and restart the gateway; no key was printed.')
    action = 'disabled' if args.disable else 'configured'
    print(f'Provider key {action}; gateway restart requested in {args.namespace} on {args.context}. No key was printed.')
    print('Wait for gateway readiness, then verify a real chat tool turn in the dashboard.')


if __name__ == '__main__':
    main()

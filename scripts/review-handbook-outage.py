#!/usr/bin/env python3
"""Bounded failure demonstration for the isolated review cluster only.

Temporarily scale only handbook-mcp to zero. Restore one replica in finally,
including after Ctrl-C; a normal run restores after at most50seconds. Requires
another client to observe Unreachable, healthy calls and failed-call audit.
"""
import argparse
import subprocess
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', default='k3d-commerce-gateway-review')
    parser.add_argument('--seconds', type=int, default=45)
    args = parser.parse_args()
    if args.context != 'k3d-commerce-gateway-review' or not 10 <= args.seconds <= 50:
        raise SystemExit('Only the isolated review context and10–50seconds are allowed.')
    command = ['kubectl', '--context', args.context, '-n', 'commerce-integrations', 'scale', 'deployment/handbook-mcp']
    try:
        subprocess.run(command + ['--replicas=0'], check=True, timeout=8)
        print(f'Handbook outage started; automatic restore in {args.seconds}seconds.', flush=True)
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        print('Ending the demonstration early; restoring the handbook.', flush=True)
    finally:
        subprocess.run(command + ['--replicas=1'], check=True, timeout=8)
        print('Handbook restored to one replica; await readiness and catalog recovery.', flush=True)


if __name__ == '__main__':
    main()

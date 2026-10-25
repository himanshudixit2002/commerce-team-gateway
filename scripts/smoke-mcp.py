#!/usr/bin/env python3
"""Protocol smoke check of an existing user's key; asks privately, never logs it."""
import argparse
import asyncio
import getpass
import os
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
import httpx2

async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://app.gateway.test/mcp')
    parser.add_argument('--call', help='Optional read-only tool name from a prior listing')
    args = parser.parse_args()
    key = os.getenv('URUMI_GATEWAY_KEY') or getpass.getpass('Your gateway API key: ')
    async with httpx2.AsyncClient(headers={'Authorization': f'Bearer {key}'}, timeout=30, trust_env=False) as http:
        transport = streamable_http_client(args.url, http_client=http)
        async with Client(transport, cache=None, read_timeout_seconds=30) as client:
            tools = await client.list_tools()
            print('Advertised tools:', ', '.join(t.name for t in tools.tools))
            if args.call:
                if any(w in args.call for w in ('create_product', 'update_order_status')):
                    raise SystemExit('This smoke script calls read-only tools only.')
                result = await client.call_tool(args.call, arguments={})
                print('Call outcome:', 'error' if result.is_error else 'success')
                print('Inspect the dashboard audit log for user attribution and returned data.')

if __name__ == '__main__':
    asyncio.run(main())

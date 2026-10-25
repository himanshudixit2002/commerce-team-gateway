#!/usr/bin/env python3
"""Loopback-only browser preview for the project's local Kubernetes virtual hosts.

No hosts-file changes are needed. This is a local review aid, never a production
proxy. It rewrites the two project origins so same-origin authentication and
WooCommerce redirects keep working through the loopback preview addresses.
"""

import argparse
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import signal
from threading import Thread
from urllib.parse import quote


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-port", type=int, default=8080)
    parser.add_argument("--dashboard-port", type=int, default=19080)
    parser.add_argument("--store-port", type=int, default=19081)
    args = parser.parse_args()
    routes = {
        args.dashboard_port: f"app.gateway.test:{args.upstream_port}",
        args.store_port: f"store.gateway.test:{args.upstream_port}",
    }
    if len({*routes, args.upstream_port}) != 3 or any(not 1024 <= port <= 65535 for port in [*routes, args.upstream_port]):
        parser.error("Choose three distinct ports between 1024 and 65535")

    def replace_urls(value: str, outward: bool) -> str:
        for port, host in routes.items():
            upstream = "http://" + host
            local = "http://localhost:" + str(port)
            source, destination = (upstream, local) if outward else (local, upstream)
            for original, replacement in (
                (source, destination),
                (source.replace("/", "\\/"), destination.replace("/", "\\/")),
                (quote(source, safe=""), quote(destination, safe="")),
            ):
                value = value.replace(original, replacement)
        return value

    class Preview(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            # URLs may contain one-time invitation or WooCommerce receipt tokens.
            pass

        def forward(self) -> None:
            port = self.server.server_port
            approved_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
            if self.headers.get("Host") not in approved_hosts:
                self.send_error(400, "Unexpected preview host")
                return
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + host for host in approved_hosts}:
                self.send_error(403, "Only same-origin local preview requests are allowed")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.send_error(400, "Invalid body length")
                return
            if not 0 <= length <= 1024 * 1024:
                self.send_error(413, "Preview request exceeds the 1 MiB limit")
                return
            headers = {
                name: replace_urls(value, False)
                for name, value in self.headers.items()
                if name.lower() not in {"host", "connection", "accept-encoding", "content-length"}
            }
            headers["Host"] = routes[port]
            if origin:
                headers["Origin"] = "http://" + routes[port]
            body = self.rfile.read(length)
            content_type = self.headers.get("Content-Type", "")
            if any(kind in content_type for kind in ("text/", "json", "x-www-form-urlencoded")):
                body = replace_urls(body.decode("utf-8"), False).encode("utf-8")
            connection = HTTPConnection("127.0.0.1", args.upstream_port, timeout=90)
            try:
                connection.request(self.command, self.path, body, headers)
                result = connection.getresponse()
                payload = result.read()
                content_type = result.getheader("Content-Type", "")
                if any(kind in content_type for kind in ("text/", "json", "javascript", "xml")):
                    payload = replace_urls(payload.decode("utf-8", errors="replace"), True).encode("utf-8")
                self.send_response(result.status)
                for name, value in result.getheaders():
                    if name.lower() not in {"content-length", "transfer-encoding", "connection", "content-encoding"}:
                        self.send_header(name, replace_urls(value, True))
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)
            except (OSError, UnicodeError):
                self.send_error(502, "Local Kubernetes ingress is unavailable")
            finally:
                connection.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = forward

    servers = [ThreadingHTTPServer(("127.0.0.1", port), Preview) for port in routes]
    for server in servers:
        Thread(target=server.serve_forever, daemon=True).start()
    print(f"Dashboard: http://localhost:{args.dashboard_port}")
    print(f"Store:     http://localhost:{args.store_port}")
    print("Loopback preview only. Press Ctrl+C to stop.", flush=True)
    try:
        signal.pause()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()

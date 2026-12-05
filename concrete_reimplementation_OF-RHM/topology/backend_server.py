#!/usr/bin/env python3
"""Backend for the v2 testbed: answers every GET with its host id, so a
prober can tell which host a vIP actually reached (E17, E19), and echoes
TCP on port 9000 for the long-lived-flow client (experiments/cost_longflow.py).

  python3 topology/backend_server.py <host_id> [port]
"""

import json
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST_ID = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 80
BODY = json.dumps({"host_id": HOST_ID}).encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *args):
        pass


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        while True:
            data = self.request.recv(4096)
            if not data:
                return
            self.request.sendall(data)


class EchoServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


threading.Thread(target=EchoServer(("0.0.0.0", 9000), Echo).serve_forever, daemon=True).start()
ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

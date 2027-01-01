"""Run the whole app on your laptop with a fake DynamoDB (moto) — no AWS needed.

    pip install "moto[dynamodb]" boto3
    python3 local_server.py
    open http://localhost:8000        (host page: http://localhost:8000/#host, password: local-host)
"""
import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

os.environ.update(AWS_DEFAULT_REGION="ap-northeast-1", AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x",
                  TABLE_NAME="xmas-local", ADMIN_KEY=os.environ.get("ADMIN_KEY", "local-host"))
from moto import mock_aws  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
mock = mock_aws()
mock.start()
import boto3  # noqa: E402

boto3.client("dynamodb").create_table(
    TableName="xmas-local", BillingMode="PAY_PER_REQUEST",
    AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
    KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}])
sys.path.insert(0, os.path.join(ROOT, "src"))
import app  # noqa: E402


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "web"), **kw)

    def _api(self, method):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n).decode() if n else None
        r = app.handler({"rawPath": self.path[4:].split("?")[0], "body": body,
                         "requestContext": {"http": {"method": method}}}, None)
        self.send_response(r["statusCode"])
        self.send_header("content-type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(r.get("body", "").encode())

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._api("GET")
        if self.path == "/config.js":
            self.send_response(200)
            self.send_header("content-type", "text/javascript")
            self.end_headers()
            return self.wfile.write(b'window.API_URL="/api";')
        return super().do_GET()

    def do_POST(self):
        self._api("POST")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"http://localhost:{port}   (host: http://localhost:{port}/#host  password: {os.environ['ADMIN_KEY']})")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

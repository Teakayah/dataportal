from __future__ import annotations

import asyncio
import datetime
import ipaddress
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from platform_core.http_client import correlation_id_var

from src import db, streamlit_app
from src.services import dd_client


def test_portal_warms_snapshot_before_streamlit_starts(client, monkeypatch):
    import app

    warmed = []
    monkeypatch.setattr(app, "prepare_ui", lambda: warmed.append(True))

    def start(args, *, prog_name):
        assert args[:2] == ["run", "app.py"]
        assert db.get_runtime().catalog_base is not None
        assert warmed == [True]

    monkeypatch.setattr(streamlit_app, "streamlit_main", start)
    streamlit_app.main()


def test_portal_requires_the_snapshot_in_a_deployed_ui(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("REDIS_URL", "redis://configured-for-deployment")

    def missing_snapshot():
        raise FileNotFoundError

    monkeypatch.setattr(streamlit_app, "check_readiness", missing_snapshot)
    monkeypatch.setattr(streamlit_app, "streamlit_main", lambda *_a, **_kw: pytest.fail("Server started"))
    with pytest.raises(RuntimeError, match="Portal search catalog is not ready"):
        streamlit_app.main()


def _test_tls_context(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(minutes=10))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    bundle = tmp_path / "ca.pem"
    bundle.write_bytes(cert.public_bytes(pem))
    private = tmp_path / "key.pem"
    private.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(bundle, private)
    return context, bundle


def test_streamlit_reuses_dictionary_tls_sockets_across_loops_and_isolates_callers(tmp_path, monkeypatch):
    context, bundle = _test_tls_context(tmp_path)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            calls.append((self.client_address, self.headers, self.path))
            body = b'{"results": [], "total_count": 0}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Set-Cookie", "session=private; Secure; Path=/")
            self.end_headers()
            self.wfile.write(body)

    monkeypatch.setenv("SSL_CERT_FILE", str(bundle))
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("DD_API_REQUIRED", "true")
    monkeypatch.setattr(socket, "getfqdn", lambda *_args: "localhost")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setenv("DD_API_URL", f"https://127.0.0.1:{server.server_port}")
            with dd_client.streamlit_dictionary_pool():
                for caller in ("first", "second"):
                    token = correlation_id_var.set(caller)
                    try:
                        page = asyncio.run(dd_client.search_table_page(caller, [], bearer_token=caller))
                        assert page is not None and page.total_count == 0
                    finally:
                        correlation_id_var.reset(token)

            monkeypatch.delenv("SSL_CERT_FILE")
            with dd_client.streamlit_dictionary_pool():
                assert asyncio.run(dd_client.search_table_page("denied", [], bearer_token="denied")) is None
        finally:
            server.shutdown()
            thread.join(timeout=5)

    first, second = calls
    assert first[0] == second[0]
    for (_, headers, path), caller in zip(calls, ("first", "second"), strict=True):
        assert headers["Authorization"] == f"Bearer {caller}"
        assert headers["X-Correlation-ID"] == caller
        assert "Cookie" not in headers
        assert path == f"/api/v1/search/datasets?q={caller}&offset=0&limit=25"

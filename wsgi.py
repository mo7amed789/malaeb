"""WSGI entry point for a normal Linux host (gunicorn / uWSGI / PythonAnywhere).

    gunicorn --workers 1 --threads 8 --bind 127.0.0.1:8091 wsgi:application

The app is a standard-library http.server application, so this adapter drives the real handler
instead of duplicating the routes: it hands it one request over a socket pair and returns what the
handler writes back. That keeps CSRF, sessions, static files, redirects and the error pages identical
to `python app.py 8091`.
"""
import os, socket, sys, threading

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as _malaeb  # noqa: E402  (the path has to be set first)
from app import H     # noqa: E402

_malaeb.init()  # create the schema and the signing key on first boot


class _Server:
    """The bits of BaseHTTPServer the handler touches."""
    server_address = ("127.0.0.1", 8091)
    server_name = "localhost"
    server_port = 8091
    daemon_threads = True


def _request_bytes(method, url, headers, body):
    lines = ["%s %s HTTP/1.1" % (method, url)]
    lines += ["%s: %s" % (k, v) for k, v in headers.items()]
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def _serve(method, url, headers, body):
    """Run one request through the real handler; return (status, headers, body)."""
    srv_sock, cli_sock = socket.socketpair()
    ip = (headers.get("X-Forwarded-For", "").split(",")[0].strip() or "127.0.0.1")

    def run():
        try:
            H(srv_sock, (ip, 0), _Server())
        except Exception:
            pass
        finally:
            try: srv_sock.close()
            except OSError: pass

    t = threading.Thread(target=run, daemon=True)
    t.start()
    chunks = []
    try:
        cli_sock.sendall(_request_bytes(method, url, headers, body))
        cli_sock.shutdown(socket.SHUT_WR)
        while True:
            part = cli_sock.recv(65536)
            if not part:
                break
            chunks.append(part)
    finally:
        cli_sock.close()
    t.join(30)
    raw = b"".join(chunks)
    head, _, payload = raw.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    if not lines or not lines[0]:
        return "502 Bad Gateway", [("Content-Type", "text/plain; charset=utf-8")], b"upstream produced no response"
    bits = lines[0].split(b" ", 2)
    status = " ".join(b.decode("latin-1") for b in bits[1:]) or "500 Internal Server Error"
    out = []
    for line in lines[1:]:
        if b":" in line:
            k, v = line.split(b":", 1)
            out.append((k.decode("latin-1"), v.strip().decode("latin-1")))
    return status, out, payload


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/") or "/"
    qs = environ.get("QUERY_STRING", "")
    url = path + ("?" + qs if qs else "")
    headers = {}
    for key, val in environ.items():
        if key.startswith("HTTP_"):
            headers[key[5:].replace("_", "-").title()] = val
    if environ.get("CONTENT_TYPE"):
        headers["Content-Type"] = environ["CONTENT_TYPE"]
    if environ.get("CONTENT_LENGTH"):
        headers["Content-Length"] = environ["CONTENT_LENGTH"]
    headers.setdefault("Host", environ.get("HTTP_HOST", "localhost"))
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    body = environ["wsgi.input"].read(length) if length > 0 else b""
    status, out_headers, payload = _serve(method, url, headers, body)
    start_response(status, out_headers)
    return [b""] if method == "HEAD" else [payload]

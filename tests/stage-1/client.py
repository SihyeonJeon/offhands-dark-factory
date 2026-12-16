"""Minimal stdlib HTTP client for the Exposure public API (black-box)."""
import http.client
import json
import threading
import time
import uuid
from urllib.parse import urlsplit

AUTO = object()


class Resp:
    def __init__(self, status, text, elapsed, method, path):
        self.status, self.text, self.elapsed = status, text, elapsed
        self.method, self.path = method, path
        try:
            self.json = json.loads(text) if text else None
        except ValueError:
            self.json = None

    def __repr__(self):
        t = self.text if len(self.text) < 400 else self.text[:400] + "..."
        return f"{self.method} {self.path} -> {self.status} {t}"


class Client:
    def __init__(self, base, timeout=15.0):
        u = urlsplit(base)
        self.host, self.port = u.hostname, u.port or 80
        self.timeout = timeout
        self.lock = threading.Lock()
        self.latencies = []  # (elapsed, method, path)

    def request(self, method, path, body=None, token=None, key=AUTO, raw=None, headers=None):
        h = {}
        if token is not None:
            h["Authorization"] = "Bearer " + token
        if method == "POST" and not path.startswith("/_test/"):
            if key is AUTO:
                key = "k-" + uuid.uuid4().hex
            if key is not None:
                h["Idempotency-Key"] = key
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode()
        elif body is not None:
            data = json.dumps(body).encode()
        if data is not None:
            h["Content-Type"] = "application/json"
        if headers:
            h.update(headers)
        last = None
        for attempt in range(3):
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            t0 = time.monotonic()
            try:
                conn.request(method, path, body=data, headers=h)
                r = conn.getresponse()
                text = r.read().decode("utf-8", "replace")
                el = time.monotonic() - t0
                with self.lock:
                    self.latencies.append((el, method, path))
                return Resp(r.status, text, el, method, path)
            except (ConnectionRefusedError, ConnectionResetError) as e:
                # connection never accepted: safe to retry (the same idempotency key is reused)
                last = e
                time.sleep(0.2)
            finally:
                conn.close()
        raise last

    def get(self, path, token=None, **kw):
        return self.request("GET", path, token=token, **kw)

    def post(self, path, body=None, token=None, **kw):
        return self.request("POST", path, body=body, token=token, **kw)

    def wait_healthy(self, timeout=60.0):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                if self.get("/health").status == 200:
                    return time.monotonic() - t0
            except OSError:
                pass
            time.sleep(0.1)
        return None

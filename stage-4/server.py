import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

from fleet import Fleet
from validation import ECOSYSTEMS, ID, Failure, decode, fields, require, reset, validate

sys.set_int_max_str_digits(0)
DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()
ROUTES = {
    ("GET", "deployments"): ("team", "ops"),
    ("GET", "exposures"): ("team", "ops"),
    ("GET", "summary"): ("ops",),
    ("GET", "advisories"): ("ops",),
    ("POST", "yanks"): ("feed",),
    ("POST", "freezes"): ("team", "ops"),
    ("POST", "releases"): ("feed",),
    ("POST", "advisories"): ("feed",),
    ("POST", "acceptances"): ("team", "ops"),
    ("POST", "amendments"): ("feed",),
    ("POST", "withdrawal"): ("feed",),
    ("POST", "exploited"): ("feed",),
    ("POST", "scans"): ("scanner",),
    ("POST", "changes"): ("ops",),
    ("POST", "plans"): ("ops",),
    ("POST", "tokens"): ("ops",),
}


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def route(method, path):
    parts = path.split("/")[1:]
    match parts:
        case ["deployments" | "advisories" as op, ident] if method == "GET":
            return op, ident
        case ["deployments", ident, "changes" | "scans" as op] if method == "POST":
            return op, ident
        case ["advisories", ident, "exploited" | "amendments" | "withdrawal" as op] if method == "POST":
            return op, ident
        case [op] if method == "POST" and op in ("releases", "advisories", "plans", "tokens", "freezes", "yanks", "acceptances"):
            return op, None
        case ["summary" | "exposures" as op] if method == "GET":
            return op, None
    raise Failure(404, "not_found")


def read(fleet, op, ident, team, query):
    if op == "advisories":
        return {"advisory": fleet.advisories[ident]}
    params = parse_qs(query, keep_blank_values=True)

    def as_of():
        values = params.get("as_of")
        if values is None:
            return fleet.day
        require(len(values) == 1 and re.fullmatch("[0-9]+", values[0]))
        day = int(values[0])
        require(fleet.floor <= day <= fleet.day)
        return day

    def known(day):
        if "known" not in params:
            return fleet.day
        values = params["known"]
        require("as_of" in params and len(values) == 1 and re.fullmatch("[0-9]+", values[0]))
        cutoff = int(values[0])
        require(max(day, fleet.known_floor) <= cutoff <= fleet.day)
        return cutoff

    if op == "deployments":
        return {"deployment": fleet.at(ident, as_of())[0]}
    if op == "summary":
        day = as_of()
        return fleet.summary(day, known(day))
    dep = params.get("deployment_id", [None])[0]
    limit = params.get("limit", ["100"])[0]
    require(re.fullmatch("[0-9]+", limit) and 1 <= int(limit) <= 500)
    after = ("", "")
    if "after" in params:
        cursor = params["after"][0]
        require(re.fullmatch(f"{ID}/{ID}", cursor))
        after = cursor.split("/")
    ecosystem = params.get("ecosystem", [None])[0]
    require(ecosystem is None or ecosystem in ECOSYSTEMS)
    day = as_of()
    cutoff = known(day)
    require(dep is None or fleet.visible(dep, team), 404, "not_found")
    return fleet.exposures(team, dep, after, int(limit), ecosystem, day, cutoff)


def project(rows):
    fleet = Fleet()
    for row in rows:
        event = json.loads(row)
        if event == ["known_floor", fleet.day]:
            fleet.known_floor = fleet.day
            continue
        if event == ["floor", fleet.day]:
            fleet.floor = fleet.day
            continue
        if len(event) == 1:
            fleet = Fleet(event[0])
            continue
        role, key, path, body, status, answer = event
        op, ident = route("POST", path)
        if status < 300:
            fleet.mutate(op, ident, body, restoring=True)
        fleet.replies[role, key] = (path, encode(body), status, encode(answer))
    return fleet


class Service:
    def __init__(self):
        self.db = sqlite3.connect(os.getenv("DB", "fleet.db"), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        # WAL commits survive a process kill. Sync at checkpoints so ordinary
        # journal writes need not wait for a disk flush per response. Host
        # power loss can roll back changes since the last sync.
        self.db.execute("PRAGMA synchronous=NORMAL")
        # A threshold checkpoint syncs both files during an ordinary commit
        # and the next writer syncs a new WAL header. Keep the quarter in
        # the WAL until a reset or import replaces the journal instead.
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        self.db.execute("CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, data BLOB)")
        self.fleet = project(self.rows())
        self.lock = threading.Lock()
        self.snapshot = None

    def rows(self):
        return (row for row, in self.db.execute("SELECT data FROM events ORDER BY seq"))

    def save(self, rows, replace=False):
        # Under the service lock, a journal change invalidates the export,
        # including a refusal that changes only the retry history.
        self.snapshot = None
        try:
            if replace:
                # Checkpoint before BEGIN so the replacement itself starts
                # the new WAL. A kill here still leaves the old state intact.
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            with self.db:
                if replace:
                    self.db.execute("DELETE FROM events")
                self.db.executemany("INSERT INTO events(data) VALUES(?)", ((r,) for r in rows))
        except sqlite3.Error:
            self.fleet = project(self.rows())
            raise

    def export(self):
        if self.snapshot is not None:
            return self.snapshot
        packed = zlib.compress(b"\n".join(self.rows()), 1)
        self.snapshot = {"stage4": base64.b64encode(packed).decode(),
                         "sha256": hashlib.sha256(packed).hexdigest()}
        return self.snapshot

    def restore(self, b):
        # Reimporting the exact current journal is an identity operation.
        if b == self.snapshot:
            return
        tag = next((x for x in ("stage1", "stage3") if x in b), "stage4")
        fields(b, tag + " sha256")
        require(type(b[tag]) is str and type(b["sha256"]) is str)
        try:
            packed = base64.b64decode(b[tag], validate=True)
            require(base64.b64encode(packed).decode() == b[tag])
            require(hashlib.sha256(packed).hexdigest() == b["sha256"])
            rows = zlib.decompress(packed).splitlines()
            fleet = project(rows)
            if tag == "stage1":
                # Both earlier services exported the same envelope.
                fleet.floor = fleet.day
                rows.append(encode(["floor", fleet.day]))
            if tag != "stage4":
                fleet.known_floor = fleet.day
                rows.append(encode(["known_floor", fleet.day]))
        except (ValueError, TypeError, KeyError, IndexError, zlib.error, Failure, RecursionError):
            raise Failure(422, "validation_failed") from None
        self.save(rows, replace=True)
        self.fleet = fleet
        self.snapshot = b if tag == "stage4" else None

    def dispatch(self, method, url, headers, data):
        path, _, query = url.partition("?")
        path = unquote(path)
        if method == "GET" and path == "/dashboard":
            return 200, DASHBOARD
        if method == "GET" and path == "/health":
            return 200, encode({"status": "ok"})
        if method == "GET" and path == "/_test/export":
            return 200, encode(self.export())
        if method == "POST" and path == "/_test/import":
            self.restore(decode(data))
            return 204, b""
        if method == "POST" and path == "/_test/reset":
            body = decode(data)
            reset(body)
            self.save([encode([body])], replace=True)
            self.fleet = Fleet(body)
            return 204, b""

        f = self.fleet
        scheme, _, token = headers.get("Authorization", "").partition(" ")
        require(scheme.lower() == "bearer" and token in f.callers, 401, "unauthenticated")
        role, team = f.callers[token]
        op, ident = route(method, path)
        require(role in ROUTES[method, op], 403, "forbidden")
        if ident is not None:
            found = (ident in f.advisories if op in ("advisories", "exploited", "amendments", "withdrawal")
                     else f.visible(ident, team))
            require(found, 404, "not_found")
        if method == "GET":
            return 200, encode(read(f, op, ident, team, query))

        key = headers.get("Idempotency-Key", "")
        require(1 <= len(key) <= 200)
        body = decode(data)
        validate(op, body, f.advisories[ident]["ecosystem"] if op == "amendments" else None)
        canonical = encode(body)
        scope = role if team is None else "team:" + team
        if (scope, key) in f.replies:
            old_path, old_body, status, answer = f.replies[scope, key]
            require((path, canonical) == (old_path, old_body), 409, "idempotency_key_reuse")
            return status, answer
        try:
            status, result = f.mutate(op, ident, body, team=team)
        except Failure as error:
            status, result = error.status, error.body
        answer = encode(result)
        self.save([encode([scope, key, path, body, status, result])])
        f.replies[scope, key] = (path, canonical, status, answer)
        return status, answer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            length = self.headers.get("Content-Length", "0")
            require(re.fullmatch("[0-9]+", length))
            data = self.rfile.read(int(length))
            with service.lock:
                status, answer = service.dispatch(self.command, self.path, self.headers, data)
        except Failure as error:
            status, answer = error.status, encode(error.body)
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", "text/html; charset=utf-8" if answer is DASHBOARD else "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_POST = do_GET


if __name__ == "__main__":
    service = Service()
    ThreadingHTTPServer.request_queue_size = 128
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), Handler).serve_forever()

"""Reference HTTP server for Exposure stage 1, used only to self-check the examiner suite.

It is NOT the product. It wraps model.Model with the HTTP contract of S§4, S§5, S§12, S§13
and plans with the S§14 starting policy. State is persisted (fsync + atomic rename) after
every state-changing response so SIGKILL restarts can be exercised.

    python3 refserver.py --port 8099 --state /tmp/exposure-ref.state
"""
import argparse
import base64
import copy
import hashlib
import json
import os
import pickle
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from model import Model, is_version, is_package, is_id, is_int, vkey

SECRET = b"examiner-refserver-export-v1"


class Refusal(Exception):
    def __init__(self, status, code, msg=""):
        self.status, self.code, self.msg = status, code, msg or code


def v422(msg):
    raise Refusal(422, "validation_failed", msg)


def obj(x, required, optional=(), where="body"):
    if not isinstance(x, dict):
        v422(f"{where} must be an object")
    for k in x:
        if k not in required and k not in optional:
            v422(f"unknown field {where}.{k}")
    for k in required:
        if k not in x:
            v422(f"missing field {where}.{k}")
    return x


def day_ok(x):
    if not is_int(x) or x < 0:
        v422("day must be an integer >= 0")


def int_in(x, lo, hi, name):
    if not is_int(x) or not lo <= x <= hi:
        v422(f"{name} must be an integer {lo}..{hi}")


def windows_ok(w):
    if not isinstance(w, list) or not w:
        v422("windows must be a non-empty list")
    for x in w:
        int_in(x, 0, 6, "window")
    if len(set(w)) != len(w):
        v422("windows must be distinct")


def ranges_ok(rs):
    if not isinstance(rs, list) or not 1 <= len(rs) <= 10:
        v422("ranges must hold 1 to 10 ranges")
    for r in rs:
        obj(r, ("introduced", "fixed"), where="range")
        for k in ("introduced", "fixed"):
            if r[k] is not None and not is_version(r[k]):
                v422("bad version in range")
        if r["introduced"] is not None and r["fixed"] is not None and not vkey(r["introduced"]) < vkey(r["fixed"]):
            v422("introduced must be older than fixed")


def reset_ok(b):
    obj(b, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    if not isinstance(b["teams"], list) or not isinstance(b["deployments"], list):
        v422("teams/deployments must be lists")
    tokens, tids, dids = [], set(), set()
    for t in b["teams"]:
        obj(t, ("team_id", "token"), where="team")
        if not is_id(t["team_id"]) or t["team_id"] in tids:
            v422("bad or duplicate team_id")
        tids.add(t["team_id"])
        tokens.append(t["token"])
    for k in ("feed_token", "scanner_token", "ops_token"):
        tokens.append(b[k])
    for tok in tokens:
        if not isinstance(tok, str) or not tok:
            v422("tokens must be non-empty strings")
    if len(set(tokens)) != len(tokens):
        v422("tokens must be unique")
    for d in b["deployments"]:
        obj(d, ("deployment_id", "team_id", "criticality", "windows"), where="deployment")
        if not is_id(d["deployment_id"]) or d["deployment_id"] in dids:
            v422("bad or duplicate deployment_id")
        dids.add(d["deployment_id"])
        if d["team_id"] not in tids:
            v422("deployment team_id not listed")
        int_in(d["criticality"], 1, 5, "criticality")
        windows_ok(d["windows"])


class State:
    def __init__(self, reset_body):
        self.model = Model(reset_body)
        self.tokens = {}  # token -> caller
        for t in reset_body["teams"]:
            self.tokens[t["token"]] = "team:" + t["team_id"]
        self.tokens[reset_body["feed_token"]] = "feed"
        self.tokens[reset_body["scanner_token"]] = "scanner"
        self.tokens[reset_body["ops_token"]] = "ops"
        self.held = set(self.tokens)
        self.idem = {}  # (caller, key) -> (path, canon body, status, body)


EMPTY = {"teams": [], "deployments": [], "feed_token": "\x00f", "scanner_token": "\x00s", "ops_token": "\x00o"}

ROUTES = {
    ("POST", "releases"): ("feed",),
    ("POST", "advisories"): ("feed",),
    ("POST", "exploited"): ("feed",),
    ("GET", "advisory"): ("ops",),
    ("POST", "scans"): ("scanner",),
    ("POST", "changes"): ("ops",),
    ("GET", "deployment"): ("ops", "team"),
    ("GET", "exposures"): ("ops", "team"),
    ("GET", "summary"): ("ops",),
    ("POST", "tokens"): ("ops",),
    ("POST", "plans"): ("ops",),
}


def route(method, path):
    parts = path.strip("/").split("/")
    if method == "POST" and parts in (["releases"], ["advisories"], ["tokens"], ["plans"]):
        return parts[0], None
    if method == "GET" and parts in (["exposures"], ["summary"]):
        return parts[0], None
    if len(parts) == 2 and parts[0] == "advisories" and method == "GET":
        return "advisory", parts[1]
    if len(parts) == 3 and parts[0] == "advisories" and parts[2] == "exploited" and method == "POST":
        return "exploited", parts[1]
    if len(parts) == 2 and parts[0] == "deployments" and method == "GET":
        return "deployment", parts[1]
    if len(parts) == 3 and parts[0] == "deployments" and parts[2] in ("scans", "changes") and method == "POST":
        return parts[2], parts[1]
    return None, None


class App:
    def __init__(self, state_file):
        self.lock = threading.Lock()
        self.state_file = state_file
        self.st = None
        if state_file and os.path.exists(state_file):
            with open(state_file, "rb") as f:
                self.st = pickle.load(f)
        if self.st is None:
            self.st = State(EMPTY)

    def persist(self):
        if not self.state_file:
            return
        tmp = self.state_file + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump(self.st, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_file)

    def handle(self, method, raw_path, headers, body):
        u = urlsplit(raw_path)
        path = u.path
        if path == "/health" and method == "GET":
            return 200, {"status": "ok"}
        if path == "/_test/reset" and method == "POST":
            b = parse_json(body)
            reset_ok(b)
            self.st = State(b)
            self.persist()
            return 204, None
        if path == "/_test/export" and method == "GET":
            payload = base64.b64encode(pickle.dumps(self.st)).decode()
            return 200, {"format": "exposure-ref-1", "payload": payload,
                         "mac": hashlib.sha256(SECRET + payload.encode()).hexdigest()}
        if path == "/_test/import" and method == "POST":
            b = parse_json(body)
            try:
                obj(b, ("format", "payload", "mac"))
                ok = b["format"] == "exposure-ref-1" and isinstance(b["payload"], str) and \
                    b["mac"] == hashlib.sha256(SECRET + b["payload"].encode()).hexdigest()
            except Refusal:
                ok = False
            if not ok:
                v422("not an export of this service")
            self.st = pickle.loads(base64.b64decode(b["payload"]))
            self.persist()
            return 204, None

        name, pid = route(method, path)
        if name is None:
            raise Refusal(404, "not_found", "no such route")
        st = self.st
        m = st.model
        # 1. token
        auth = headers.get("Authorization", "")
        tok = auth[7:] if auth.startswith("Bearer ") else None
        caller = st.tokens.get(tok) if tok else None
        if caller is None:
            raise Refusal(401, "unauthenticated")
        # 2. permission
        role = caller.split(":")[0]
        if role not in ROUTES[(method, name)]:
            raise Refusal(403, "forbidden")
        team = caller[5:] if role == "team" else None
        # 3. path ids
        if name in ("advisory", "exploited") and pid not in m.advisories:
            raise Refusal(404, "not_found")
        if name in ("deployment", "scans", "changes"):
            if pid not in m.deps or (team and m.deps[pid]["team_id"] != team):
                raise Refusal(404, "not_found")
        # GETs
        if method == "GET":
            return self.get(name, pid, team, parse_qs(u.query, keep_blank_values=True))
        # 4. body
        b = parse_json(body)
        validate(name, b)
        key = headers.get("Idempotency-Key")
        if key is None or not 1 <= len(key) <= 200:
            v422("Idempotency-Key must be 1 to 200 characters")
        # 5. repeated key
        canon = json.dumps(b, sort_keys=True)
        rec = st.idem.get((caller, key))
        if rec is not None:
            if rec[0] == path and rec[1] == canon:
                return rec[2], copy.deepcopy(rec[3])
            raise Refusal(409, "idempotency_key_reuse")
        try:
            # 6. stale_time
            if b["day"] < m.day:
                raise Refusal(409, "stale_time")
            status, out = self.mutate(name, pid, b)
        except Refusal as r:
            status, out = r.status, {"error": {"code": r.code, "message": r.msg}}
        st.idem[(caller, key)] = (path, canon, status, copy.deepcopy(out))
        self.persist()
        return status, out

    def get(self, name, pid, team, q):
        m = self.st.model
        if name == "advisory":
            return 200, {"advisory": m.advisory_view(pid)}
        if name == "deployment":
            return 200, {"deployment": m.deployment_view(pid)}
        if name == "summary":
            return 200, m.summary()
        # exposures
        dep = q.get("deployment_id", [None])[0]
        lim = q.get("limit", ["100"])[0]
        after = q.get("after", [None])[0]
        if not (lim.isascii() and lim.isdigit()) or not 1 <= int(lim) <= 500:
            v422("limit must be 1..500")
        lim = int(lim)
        if after is not None:
            parts = after.split("/")
            if len(parts) != 2 or not all(is_id(p) for p in parts):
                v422("after must be <deployment_id>/<advisory_id>")
            after = tuple(parts)
        if dep is not None and (dep not in m.deps or (team and m.deps[dep]["team_id"] != team)):
            raise Refusal(404, "not_found")
        rows = m.exposure_list(team=team, dep_id=dep)
        if after is not None:
            rows = [r for r in rows if (r["deployment_id"], r["advisory_id"]) > after]
        return 200, {"exposures": rows[:lim], "has_more": len(rows) > lim}

    def mutate(self, name, pid, b):
        st, m = self.st, self.st.model
        if name == "releases":
            e = m.release(b["package"], b["version"], b["day"])
            if e:
                raise Refusal(409, e)
            return 201, {"release": {"package": b["package"], "version": b["version"], "day": b["day"]}}
        if name == "advisories":
            e = m.publish(b["advisory_id"], b["package"], b["ranges"], b["severity"], b["likelihood"], b["day"])
            if e:
                raise Refusal(409, e)
            return 201, {"advisory": m.advisory_view(b["advisory_id"])}
        if name == "exploited":
            e = m.exploit(pid, b["day"])
            if e:
                raise Refusal(409, e)
            return 200, {"advisory": m.advisory_view(pid)}
        if name == "scans":
            e = m.scan(pid, b["packages"], b["day"])
            if e:
                raise Refusal(409, e)
            return 200, {"deployment": m.deployment_view(pid)}
        if name == "changes":
            m.change(pid, b["day"], b.get("criticality"), b.get("windows"))
            return 200, {"deployment": m.deployment_view(pid)}
        if name == "tokens":
            if "team_id" in b:
                if b["team_id"] not in m.teams:
                    raise Refusal(404, "not_found")
                who, out = "team:" + b["team_id"], {"team_id": b["team_id"], "day": b["day"]}
            else:
                who, out = b["role"], {"role": b["role"], "day": b["day"]}
            if b["token"] in st.held:
                raise Refusal(409, "token_taken")
            for t, c in list(st.tokens.items()):
                if c == who:
                    del st.tokens[t]
            st.tokens[b["token"]] = who
            st.held.add(b["token"])
            m.advance(b["day"])
            return 200, {"token": out}
        if name == "plans":
            if b["day"] in m.plans:
                raise Refusal(409, "already_planned")
            ups = m.starting_policy(b["day"], b["slots"])
            plan = {"day": b["day"], "slots": b["slots"], "upgrades": ups}
            m.plans[b["day"]] = plan
            m.advance(b["day"])
            return 201, {"plan": plan}
        raise AssertionError(name)


def parse_json(body):
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        v422("malformed JSON")


def validate(name, b):
    if name == "releases":
        obj(b, ("package", "version", "day"))
        if not is_package(b["package"]) or not is_version(b["version"]):
            v422("bad package or version")
    elif name == "advisories":
        obj(b, ("advisory_id", "package", "ranges", "severity", "likelihood", "day"))
        if not is_id(b["advisory_id"]) or not is_package(b["package"]):
            v422("bad advisory_id or package")
        ranges_ok(b["ranges"])
        int_in(b["severity"], 0, 100, "severity")
        int_in(b["likelihood"], 0, 1000, "likelihood")
    elif name == "exploited":
        obj(b, ("day",))
    elif name == "scans":
        obj(b, ("day", "packages"))
        if not isinstance(b["packages"], list):
            v422("packages must be a list")
        seen = set()
        for p in b["packages"]:
            obj(p, ("package", "version"), where="package")
            if not is_package(p["package"]) or not is_version(p["version"]):
                v422("bad package or version")
            if p["package"] in seen:
                v422("package listed twice")
            seen.add(p["package"])
    elif name == "changes":
        obj(b, ("day",), ("criticality", "windows"))
        if "criticality" not in b and "windows" not in b:
            v422("need criticality or windows")
        if "criticality" in b:
            int_in(b["criticality"], 1, 5, "criticality")
        if "windows" in b:
            windows_ok(b["windows"])
    elif name == "tokens":
        if not isinstance(b, dict):
            v422("body must be an object")
        if ("role" in b) == ("team_id" in b):
            v422("exactly one of role or team_id")
        if "role" in b:
            obj(b, ("role", "token", "day"))
            if b["role"] not in ("feed", "scanner"):
                v422("role must be feed or scanner")
        else:
            obj(b, ("team_id", "token", "day"))
            if not is_id(b["team_id"]):
                v422("bad team_id")
        if not isinstance(b["token"], str) or not b["token"]:
            v422("token must be a non-empty string")
    elif name == "plans":
        obj(b, ("day", "slots"))
        int_in(b["slots"], 0, 1000, "slots")
    day_ok(b["day"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8099")))
    ap.add_argument("--state", default=None)
    a = ap.parse_args()
    app = App(a.state)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _do(self, method):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            with app.lock:
                try:
                    status, out = app.handle(method, self.path, self.headers, body)
                except Refusal as r:
                    status, out = r.status, {"error": {"code": r.code, "message": r.msg}}
            data = b"" if out is None else json.dumps(out).encode()
            self.send_response(status)
            if out is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._do("GET")

        def do_POST(self):
            self._do("POST")

    ThreadingHTTPServer.request_queue_size = 128
    srv = ThreadingHTTPServer(("0.0.0.0", a.port), H)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()

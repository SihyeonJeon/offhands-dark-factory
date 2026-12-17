"""Examiner's stage-2 reference server: refserver.py widened with model2 (ecosystems, slots,
yanks, freezes) and a minimal dashboard. Only for self-checking suite2.py; not the product.
It cannot import a stage-1 product export (that format is the product's own), so R128 is
self-checked only against the product.

    python3 refserver2.py --port 18097 [--state FILE]
"""
import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stage-1"))
sys.path.insert(0, HERE)

import refserver as R                      # noqa: E402
from model2 import Model2, is_version, vcmp, ECOSYSTEMS  # noqa: E402
from model import is_package, is_id, is_int  # noqa: E402

Refusal, v422, obj = R.Refusal, R.v422, R.obj


class State2(R.State):
    def __init__(self, reset_body):
        super().__init__(reset_body)
        self.model = Model2(reset_body)


R.ROUTES[("POST", "yanks")] = ("feed",)
R.ROUTES[("POST", "freezes")] = ("ops", "team")
_route1 = R.route


def route2(method, path):
    parts = path.strip("/").split("/")
    if method == "POST" and parts in (["yanks"], ["freezes"]):
        return parts[0], None
    return _route1(method, path)


R.route = route2


def eco_of(x):
    if "ecosystem" not in x:
        return "plain"
    if x["ecosystem"] not in ECOSYSTEMS:
        v422("bad ecosystem")
    return x["ecosystem"]


def validate2(name, b):
    if name == "releases" or name == "yanks":
        obj(b, ("package", "version", "day"), ("ecosystem",))
        e = eco_of(b)
        if not is_package(b["package"]) or not is_version(e, b["version"]):
            v422("bad package or version")
    elif name == "advisories":
        obj(b, ("advisory_id", "package", "ranges", "severity", "likelihood", "day"), ("ecosystem",))
        e = eco_of(b)
        if not is_id(b["advisory_id"]) or not is_package(b["package"]):
            v422("bad id or package")
        rs = b["ranges"]
        if not isinstance(rs, list) or not 1 <= len(rs) <= 10:
            v422("ranges")
        for r in rs:
            obj(r, ("introduced", "fixed"), where="range")
            for k in ("introduced", "fixed"):
                if r[k] is not None and not is_version(e, r[k]):
                    v422("bad bound")
            if r["introduced"] is not None and r["fixed"] is not None and vcmp(e, r["introduced"], r["fixed"]) >= 0:
                v422("introduced must be older than fixed")
        R.int_in(b["severity"], 0, 100, "severity")
        R.int_in(b["likelihood"], 0, 1000, "likelihood")
    elif name == "scans":
        obj(b, ("day", "packages"))
        if not isinstance(b["packages"], list):
            v422("packages")
        seen = set()
        for p in b["packages"]:
            obj(p, ("package", "version"), ("ecosystem",), where="package")
            e = eco_of(p)
            if not is_package(p["package"]) or not is_version(e, p["version"]):
                v422("bad package or version")
            if (e, p["package"]) in seen:
                v422("twice")
            seen.add((e, p["package"]))
    elif name == "freezes":
        obj(b, ("deployment_id", "from", "until", "day"))
        if not is_id(b["deployment_id"]):
            v422("bad id")
        R.day_ok(b["day"])
        for k in ("from", "until"):
            if not is_int(b[k]):
                v422(k)
        if b["from"] < b["day"] or b["until"] < b["from"]:
            v422("from >= day, until >= from")
    else:
        return R.validate(name, b)
    R.day_ok(b["day"])


class App2(R.App):
    def __init__(self, state_file):
        super().__init__(state_file)
        if not isinstance(self.st, State2):
            self.st = State2(R.EMPTY)

    def handle(self, method, raw_path, headers, body):
        path = urlsplit(raw_path).path
        if path == "/_test/reset" and method == "POST":
            b = R.parse_json(body)
            R.reset_ok(b)
            self.st = State2(b)
            self.persist()
            return 204, None
        if path == "/dashboard" and method == "GET":
            return 200, DASHBOARD
        return super().handle(method, raw_path, headers, body)

    def get(self, name, pid, team, q):
        m = self.st.model
        if name == "deployment":
            return 200, {"deployment": m.deployment_view(pid)}
        if name != "exposures":
            return super().get(name, pid, team, q)
        eco = q.get("ecosystem", [None])[0]
        if eco is not None and eco not in ECOSYSTEMS:
            v422("ecosystem")
        status, out = super().get(name, pid, team, {k: v for k, v in q.items() if k != "ecosystem"})
        dep = q.get("deployment_id", [None])[0]
        lim = int(q.get("limit", ["100"])[0])
        after = q.get("after", [None])[0]
        rows = m.exposure_list(team=team, dep_id=dep, eco=eco)
        if after is not None:
            rows = [r for r in rows if (r["deployment_id"], r["advisory_id"]) > tuple(after.split("/"))]
        return 200, {"exposures": rows[:lim], "has_more": len(rows) > lim}

    def mutate(self, name, pid, b):
        st, m = self.st, self.st.model
        caller_team = getattr(self, "_team", None)
        if name == "releases":
            e = eco_of(b)
            err = m.release(e, b["package"], b["version"], b["day"])
            if err:
                raise Refusal(409, err)
            return 201, m.release_view(e, b["package"], b["version"], b["day"])
        if name == "yanks":
            e = eco_of(b)
            rel = m.released_as(e, b["package"], b["version"])
            err = m.yank(e, b["package"], b["version"], b["day"])
            if err:
                raise Refusal(409, err)
            return 200, {"yank": {"ecosystem": e, "package": b["package"], "version": rel, "day": b["day"]}}
        if name == "advisories":
            err = m.publish(b["advisory_id"], eco_of(b), b["package"], b["ranges"], b["severity"], b["likelihood"], b["day"])
            if err:
                raise Refusal(409, err)
            return 201, {"advisory": m.advisory_view(b["advisory_id"])}
        if name == "scans":
            err = m.scan(pid, b["packages"], b["day"])
            if err:
                raise Refusal(409, err)
            return 200, {"deployment": m.deployment_view(pid)}
        if name == "changes":
            m.change(pid, b["day"], b.get("criticality"), b.get("windows"))
            return 200, {"deployment": m.deployment_view(pid)}
        if name == "freezes":
            d = b["deployment_id"]
            if d not in m.deps or (caller_team and m.deps[d]["team_id"] != caller_team):
                raise Refusal(404, "not_found")
            m.freeze(d, b["from"], b["until"], b["day"])
            return 201, {"freeze": dict(b)}
        if name == "plans":
            if b["day"] in m.plans:
                raise Refusal(409, "already_planned")
            plan = {"day": b["day"], "slots": b["slots"], "upgrades": m.starting_policy(b["day"], b["slots"])}
            m.plans[b["day"]] = plan
            m.advance(b["day"])
            return 201, {"plan": plan}
        return super().mutate(name, pid, b)


R.validate_orig = R.validate
_validate1 = R.validate


def _validate_dispatch(name, b):
    if name in ("releases", "yanks", "advisories", "scans", "freezes"):
        return validate2(name, b)
    return _validate1(name, b)


DASHBOARD = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>ref dashboard</title><style>body{font-family:sans-serif;margin:1em}#err{color:#b00}</style></head><body>
<input data-testid="dashboard-token" id="tok"><button data-testid="dashboard-open" id="open">Open</button>
<button data-testid="dashboard-refresh" id="ref">Refresh</button>
<div data-testid="dashboard-error" id="err" hidden></div>
<div id="fleet" hidden>
<span data-testid="summary-day"></span> <span data-testid="summary-open-exposures"></span>
<span data-testid="summary-overdue"></span> <span data-testid="summary-exploited-open"></span>
<span data-testid="summary-risk"></span>
<select data-testid="exposures-ecosystem" id="eco"><option value="">all</option><option>plain</option>
<option>wren</option><option>heron</option><option>crane</option></select>
<div data-testid="exposures" id="rows"></div></div>
<script>
let token = null;
const $ = id => document.getElementById(id);
async function load(t) {
  const h = {Authorization: 'Bearer ' + t};
  const s = await fetch('/summary', {headers: h});
  if (s.status !== 200) { $('fleet').hidden = true; $('err').hidden = false; $('err').textContent = 'Not the ops token'; return; }
  const sum = await s.json();
  const e = $('eco').value;
  const x = await (await fetch('/exposures?limit=50' + (e ? '&ecosystem=' + e : ''), {headers: h})).json();
  token = t; $('err').hidden = true; $('fleet').hidden = false;
  for (const [k, id] of [['day','summary-day'],['open_exposures','summary-open-exposures'],['overdue','summary-overdue'],
                         ['exploited_open','summary-exploited-open'],['risk','summary-risk']])
    document.querySelector('[data-testid="' + id + '"]').textContent = String(sum[k]);
  $('rows').innerHTML = '';
  for (const r of x.exposures) {
    const b = 'exposure-' + r.deployment_id + '/' + r.advisory_id;
    const d = document.createElement('div'); d.setAttribute('data-testid', b);
    const st = r.exploited ? 'exploited' : r.overdue ? 'overdue' : 'open';
    for (const [s, v] of [['package', r.ecosystem + ' ' + r.package], ['version', r.version], ['due', String(r.fix_by)], ['state', st]]) {
      const c = document.createElement('span'); c.setAttribute('data-testid', b + '-' + s); c.textContent = v; d.appendChild(c); d.append(' ');
    }
    $('rows').appendChild(d);
  }
}
$('open').onclick = () => load($('tok').value);
$('ref').onclick = () => load(token || $('tok').value);
$('eco').onchange = () => token && load(token);
</script></body></html>"""


def main():
    R.validate = _validate_dispatch
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18097")))
    ap.add_argument("--state", default=None)
    a = ap.parse_args()
    app = App2(a.state)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _do(self, method):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            with app.lock:
                # remember the caller's team for /freezes ownership (state check)
                auth = self.headers.get("Authorization", "")
                caller = app.st.tokens.get(auth[7:]) if auth.startswith("Bearer ") else None
                app._team = caller[5:] if caller and caller.startswith("team:") else None
                try:
                    status, out = app.handle(method, self.path, self.headers, body)
                except Refusal as r:
                    status, out = r.status, {"error": {"code": r.code, "message": r.msg}}
            if isinstance(out, str):
                data, ctype = out.encode(), "text/html; charset=utf-8"
            else:
                data, ctype = (b"" if out is None else json.dumps(out).encode()), "application/json"
            self.send_response(status)
            if data:
                self.send_header("Content-Type", ctype)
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

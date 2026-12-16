import json
import re
from functools import lru_cache

ID = r"[a-zA-Z0-9_.:-]{1,64}"
PACKAGE = r"[a-z0-9][a-z0-9-]{0,63}"
PART = r"(?:0|[1-9][0-9]{0,8})"


class Failure(Exception):
    def __init__(self, status, code):
        self.status = status
        self.body = {"error": {"code": code, "message": code.replace("_", " ")}}


def require(condition, status=422, code="validation_failed"):
    if not condition:
        raise Failure(status, code)


def unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj))
    return obj


def decode(data):
    try:
        obj = json.loads(data.decode(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Failure(422, "validation_failed") from None
    require(type(obj) is dict)
    return obj


def fields(obj, names):
    require(type(obj) is dict and obj.keys() == set(names.split()))


def integer(n, lo=0, hi=None):
    require(type(n) is int and n >= lo and (hi is None or n <= hi))


def string(s, pattern=None):
    require(type(s) is str and s and (not pattern or re.fullmatch(pattern, s)))


@lru_cache(10000)
def version(s):
    return tuple(map(int, s.split(".")))


def check_version(s):
    string(s, rf"{PART}\.{PART}\.{PART}")


def settings(obj):
    if "windows" in obj:
        w = obj["windows"]
        require(type(w) is list and w)
        for n in w:
            integer(n, 0, 6)
        require(len(w) == len(set(w)))
    if "criticality" in obj:
        integer(obj["criticality"], 1, 5)


def reset(obj):
    fields(obj, "teams deployments feed_token scanner_token ops_token")
    require(type(obj["teams"]) is list and type(obj["deployments"]) is list)
    tokens = [obj[r + "_token"] for r in ("feed", "scanner", "ops")]
    teams, deps = set(), set()
    for t in obj["teams"]:
        fields(t, "team_id token")
        string(t["team_id"], ID)
        require(t["team_id"] not in teams)
        teams.add(t["team_id"])
        tokens.append(t["token"])
    for token in tokens:
        string(token)
    require(len(tokens) == len(set(tokens)))
    for d in obj["deployments"]:
        fields(d, "deployment_id team_id criticality windows")
        string(d["deployment_id"], ID)
        string(d["team_id"], ID)
        require(d["deployment_id"] not in deps and d["team_id"] in teams)
        deps.add(d["deployment_id"])
        settings(d)


def release(obj):
    string(obj["package"], PACKAGE)
    check_version(obj["version"])


def validate(op, b):
    integer(b.get("day"))
    if op == "tokens":
        if "role" in b:
            fields(b, "role token day")
            require(b["role"] in ("feed", "scanner"))
        else:
            fields(b, "team_id token day")
            string(b["team_id"], ID)
        string(b["token"])
    elif op == "releases":
        fields(b, "package version day")
        release(b)
    elif op == "advisories":
        fields(b, "advisory_id package ranges severity likelihood day")
        string(b["advisory_id"], ID)
        string(b["package"], PACKAGE)
        integer(b["severity"], 0, 100)
        integer(b["likelihood"], 0, 1000)
        require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            fields(r, "introduced fixed")
            lo, hi = r["introduced"], r["fixed"]
            for v in (lo, hi):
                if v is not None:
                    check_version(v)
            if lo and hi:
                require(version(lo) < version(hi))
    elif op == "exploited":
        fields(b, "day")
    elif op == "scans":
        fields(b, "day packages")
        require(type(b["packages"]) is list)
        seen = set()
        for item in b["packages"]:
            fields(item, "package version")
            release(item)
            require(item["package"] not in seen)
            seen.add(item["package"])
    elif op == "changes":
        require(2 <= len(b) and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif op == "plans":
        fields(b, "day slots")
        integer(b["slots"], 0, 1000)
    else:
        raise Failure(404, "not_found")

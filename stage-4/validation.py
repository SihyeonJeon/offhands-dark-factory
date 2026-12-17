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


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
SUFFIXES = (".dev", "a", "b", "rc", None, ".post")
CRANE_ORDER = {c: i for i, c in enumerate("~ ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz.+")}


def package(obj):
    return obj.get("ecosystem", "plain"), obj["package"]


def crane_runs(part):
    runs = []
    for match in re.finditer(r"([^0-9]*)([0-9]*)", part):
        letters, digits = match.groups()
        # The final empty match supplies the sentinel so '~' precedes end.
        ranks = tuple(CRANE_ORDER[c] for c in letters) + (CRANE_ORDER[" "],)
        runs.append((ranks, int(digits or 0)))
    return tuple(runs)


@lru_cache(32000)
def version(eco, text):
    if eco == "crane":
        m = re.fullmatch(rf"(?:({PART}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?", text)
        require(m and not re.search("[0-9]{10}", text))
        return int(m[1] or 0), crane_runs(m[2]), crane_runs(m[3] or "0")
    if eco == "heron":
        m = re.fullmatch(rf"(?:({PART})!)?({PART}(?:\.{PART}){{0,4}})(?:(\.dev|a|b|rc|\.post)({PART}))?", text)
        require(m)
        release = tuple(map(int, m[2].split(".")))
        return int(m[1] or 0), release + (0,) * (5-len(release)), SUFFIXES.index(m[3]), int(m[4] or 0)
    core, build, metadata = text.partition("+")
    core, pre, identifiers = core.partition("-")
    require(re.fullmatch(rf"{PART}\.{PART}\.{PART}", core))
    numbers = tuple(map(int, core.split(".")))
    if eco == "plain":
        require(not build and not pre)
        return numbers
    parts = []
    for present, value in ((build, metadata), (pre, identifiers)):
        if present:
            require(all(re.fullmatch("[0-9A-Za-z-]+", item) for item in value.split(".")))
    if pre:
        for item in identifiers.split("."):
            if item.isdigit():
                require(re.fullmatch(PART, item))
                parts.append((1, int(item)))
            else:
                parts.append((0, item))
    return numbers, not pre, tuple(parts)


def check_version(eco, text):
    require(eco in ECOSYSTEMS and type(text) is str and 0 < len(text) <= 64)
    version(eco, text)


def package_fields(obj, names):
    require(type(obj) is dict)
    fields(obj, names + (" ecosystem" if "ecosystem" in obj else ""))
    require(package(obj)[0] in ECOSYSTEMS)
    string(obj["package"], PACKAGE)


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


def check_range(eco, r):
    fields(r, "introduced fixed")
    lo, hi = r["introduced"], r["fixed"]
    for v in (lo, hi):
        if v is not None:
            check_version(eco, v)
    if lo and hi:
        require(version(eco, lo) < version(eco, hi))


def validate(op, b, eco=None):
    integer(b.get("day"))
    if op == "tokens":
        if "role" in b:
            fields(b, "role token day")
            require(b["role"] in ("feed", "scanner"))
        else:
            fields(b, "team_id token day")
            string(b["team_id"], ID)
        string(b["token"])
    elif op in ("releases", "yanks"):
        extra = " requires" if op == "releases" and "requires" in b else ""
        package_fields(b, "package version day" + extra)
        if extra:
            deps = b["requires"]
            require(type(deps) is list and len(deps) <= 10)
            seen = {b["package"]}
            for entry in deps:
                fields(entry, "package range")
                string(entry["package"], PACKAGE)
                require(entry["package"] not in seen)
                seen.add(entry["package"])
                check_range(package(b)[0], entry["range"])
        check_version(package(b)[0], b["version"])
    elif op == "freezes":
        fields(b, "deployment_id day from until")
        string(b["deployment_id"], ID)
        integer(b["from"], b["day"])
        integer(b["until"], b["from"])
    elif op == "advisories":
        package_fields(b, "advisory_id package ranges severity likelihood day")
        string(b["advisory_id"], ID)
        eco = package(b)[0]
        integer(b["severity"], 0, 100)
        integer(b["likelihood"], 0, 1000)
        require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            check_range(eco, r)
    elif op == "exploited":
        fields(b, "day since" if "since" in b else "day")
        integer(b.get("since", b["day"]), 0, b["day"])
    elif op == "amendments":
        require(len(b) >= 2 and b.keys() <= {"day", "ranges", "severity"})
        if "severity" in b:
            integer(b["severity"], 0, 100)
        if "ranges" in b:
            require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
            for r in b["ranges"]:
                check_range(eco, r)
    elif op == "withdrawal":
        fields(b, "day")
    elif op == "acceptances":
        fields(b, "deployment_id advisory_id until day")
        string(b["deployment_id"], ID)
        string(b["advisory_id"], ID)
        integer(b["until"], b["day"])
    elif op == "scans":
        fields(b, "day packages")
        require(type(b["packages"]) is list)
        seen = set()
        for item in b["packages"]:
            package_fields(item, "package version")
            check_version(package(item)[0], item["version"])
            require(package(item) not in seen)
            seen.add(package(item))
    elif op == "changes":
        require(2 <= len(b) and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif op == "plans":
        fields(b, "day slots")
        integer(b["slots"], 0, 1000)
    else:
        raise Failure(404, "not_found")

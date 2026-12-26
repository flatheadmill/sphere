"""Run with python3 tests/features.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()


def call(*args, req=None, error=None):
    data = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = subprocess.run([exe, *map(str, args)], input=data, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, p.stderr)
        assert json.loads(p.stderr)["error"] == error, p.stderr
    else:
        assert not p.returncode, (args, p.stderr)
    return p.stdout


def db(*args, **kw):
    return call("db", directory, *args, **kw)


def batch(cmd, requests):
    data = db(cmd, req=requests)
    assert data.endswith(b"\n") and b"\r" not in data and data.count(b"\n") == len(requests)
    return [json.loads(line) for line in data.splitlines()]


def square(a, b):
    return [[a, a], [b, a], [b, b], [a, b], [a, a]]


def point(x, y):
    return dict(type="Point", coordinates=[x, y])


def feature(geometry, props, **extra):
    return dict(type="Feature", geometry=geometry, properties=props, **extra)


area = dict(type="MultiPolygon", coordinates=[
    [square(0, 6), square(3, 4)[::-1]], [square(10, 12)]])
line = dict(type="LineString", coordinates=[[-1, 1], [1, 1], [2.000000001, 2]])
name = 'a  b\t"c"\r\n\\n\u2028d'
big = 9007199254740993
items = [
    feature(area, dict(kind="area", nested=[dict(name=name)]), id="same", feature=[1, 2]),
    feature(point(1, 1), dict(kind="place"), id="same"),
    feature(point(2.000000001, 2), dict(kind="place"), id=big),
    feature(line, dict(kind="place")),
    feature(point(11, 11), None, id=name),
]
cap = dict(center=[0, 0], radians=1)
places = dict(path=["kind"], eq="place")
areas = dict(path=["kind"], eq="area")
join = dict(relation="intersects", left=areas, right=places)


def check(live):
    dump = db("dump")
    assert b"\r\n" in dump and b"\t" in dump
    records = dump.split(b"\x1e")[1:]
    assert [json.loads(b) for b in records] == [items[i-1] for i in live]
    values = dict(zip(live, records, strict=True))
    raw = db("query", req=dict(cap, features=True))
    for record in records:
        assert b'"feature":' + record.translate(None, b"\r\n") in raw
    assert b'"id":9007199254740993' in raw
    for cmd in ["query", "verify"]:
        for q in [cap, places, dict(cap, **places), dict(intersects=area), dict(places, limit=1),
                  dict(cap, limit=0), dict(places, eq="none")]:
            bare, full, off = batch(cmd, [q, dict(q, features=True), dict(q, features=False)])
            assert bare["total"] == full["total"] == off["total"]
            for m in full["matches"]:
                assert m.pop("feature") == json.loads(values[m["ordinal"]])
            assert bare["matches"] == full["matches"] == off["matches"]
    hits = [i for i in [2, 3, 4] if i in live]
    for drive in ["left", "right"]:
        for base in [join, dict(relation="intersects", left=places)]:
            for result in ["pairs", "left", "right"]:
                q = dict(base, drive=drive, result=result)
                bare, = batch("join", [q])
                assert bare["total"] > 0
                if base == join and result == "pairs":
                    assert [(m["left"]["ordinal"], m["right"]["ordinal"])
                            for m in bare["matches"]] == [(1, i) for i in hits]
                choices = [["left"], ["right"], ["right", "left"]] if result == "pairs" else [[result]]
                for roles in choices:
                    for limit in [0, 1, 10]:
                        full, = batch("join", [dict(q, features=roles, limit=limit)])
                        assert full["total"] == bare["total"]
                        for match in full["matches"]:
                            for role in roles:
                                m = match[role] if result == "pairs" else match
                                assert m.pop("feature") == json.loads(values[m["ordinal"]])
                        assert full["matches"] == bare["matches"][:limit]


def invalid():
    for bad in [None, 1, "true", ["left"], {}]:
        for q in [cap, places]:
            db("query", req=dict(q, features=bad), error="features")
    db("verify", req=b'{"path":["kind"],"eq":"place","features":true,"features":false}',
       error="duplicate_key")
    for bad in [None, True, False, "left", [], [1], ["both"], ["left", "left"], ["right", "right"]]:
        db("join", req=dict(join, features=bad), error="features")
    for role, other in [("left", "right"), ("right", "left")]:
        db("join", req=dict(left=places, relation="intersects", result=role, features=[other]),
           error="features")
        for roles in [[other], [role, other]]:
            db("join", req=dict(join, result=role, features=roles), error="features")
        db("join", req=dict(join, **{role: dict(places, features=False)}), error="condition")
    call("ingest", source, root / "segment")
    for cmd in ["query", "verify"]:
        call(cmd, root / "segment", req=dict(cap, features=False), error="query_member")


def large():
    path = dict(type="LineString", coordinates=[[i / 10000, 0] for i in range(10000)])
    first = feature(path, dict(kind="place"), extra="x" * 150000)
    last = feature(point(7, 8), dict(kind="place"))
    source.write_bytes(b"".join(b"\x1e" + json.dumps(x).encode() + b"\n" for x in [first, last]))
    call("init", directory)
    db("add", source, "two", 1)
    q = dict(places, features=True)
    full, = batch("query", [q])
    assert [m["feature"] for m in full["matches"]] == [first, last]

    with subprocess.Popen([exe, "db", directory, "query"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        p.stdout.close()
        p.stdin.write(json.dumps(q).encode())
        p.stdin.close()
        assert p.wait(timeout=10) != 0

    # Damage the second geometry. Property selection does not read it.
    inv = json.loads(db("inspect"))
    key = inv["entries"][1]["file"]["key"]
    segment = directory / f"sphere.{inv['directory']}.{key}"
    data = segment.read_bytes()
    marker = struct.pack("<BBIIii", 1, 1, 1, 0, 70000000, 80000000)
    assert data.count(marker) == 1
    segment.write_bytes(data.replace(marker, b"\xff" + marker[1:]))
    bare, short, empty = batch("query", [places, dict(q, limit=1), dict(q, limit=0)])
    assert bare["total"] == short["total"] == empty["total"] == 2
    assert short["matches"] == full["matches"][:1] and not empty["matches"]
    # Cap refinement fails before output. Reconstruction fails after
    # the first large match has already filled the buffer.
    db("query", req=dict(cap, features=True), error="geometry_shape")
    p = subprocess.run([exe, "db", directory, "query"], input=json.dumps(q).encode(),
                       capture_output=True, timeout=30)
    assert p.returncode == 2 and json.loads(p.stderr)["error"] == "geometry_shape"
    assert len(p.stdout) >= 65536 and b"\n" not in p.stdout


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    directory = root / "places"
    source = root / "input"
    with source.open("wb") as stream:
        for item in items:
            text = json.dumps(item, ensure_ascii=False, indent="\t").replace("\n", "\r\n")
            stream.write(b"\x1e" + text.encode() + b"\n")
    call("init", directory)
    assert not json.loads(db("add", source, "one", 1))["rejected"]
    invalid()
    check([1, 2, 3, 4, 5])
    db("merge")
    check([1, 2, 3, 4, 5])
    db("delete", req=[2])
    check([1, 3, 4, 5])
    db("merge")
    check([1, 3, 4, 5])
    directory = root / "large"
    large()
    print("selected feature checks passed")

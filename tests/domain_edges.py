"""Run with python3 tests/domain_edges.py PATH_TO_SPHERE."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile


exe = Path(sys.argv[1]).resolve()
number = dict(path=["p", "n"], kind="number")
string = dict(path=["s"], kind="string")
vector = dict(path=["v"], kind="vector", dimension=2)
group = dict(path=["g"], children=[dict(name="a", kind="number"),
                                  dict(name="b", kind="string")])
config = dict(columns=dict(budget=67108864, roots=[vector, string, number]),
              numeric=dict(paths=[["other"], ["p", "n"]]), groups=[group])


def run(*args, request=None, reject=False):
    p = subprocess.run([exe, *map(str, args)], cwd=work, input=json.dumps(request).encode(),
                       capture_output=True, env=dict(os.environ, BLOOD_THREADS="4"), timeout=30)
    if reject:
        assert p.returncode == 2 and not p.stdout, (args, request, p)
        return json.loads(p.stderr)["error"]
    assert p.returncode == 0, (args, request, p.stderr)
    return [json.loads(line.removeprefix(b"\x1e")) for line in p.stdout.splitlines()]


def one(*args, **kw):
    result, = run(*args, **kw)
    return result


def db(name, *args, **kw):
    return one("db", name, *args, **kw)


def declaration(roots, budget=67108864, **kw):
    return dict(columns=dict(budget=budget, roots=roots), **kw)


def load(name, settings, rows, batch=250, rejected=0):
    (work / "settings").write_text(json.dumps(settings))
    one("init", name, "settings")
    with (work / "input").open("wb") as stream:
        for props in rows:
            feature = dict(type="Feature", geometry=dict(type="Point", coordinates=[0, 0]),
                           properties=props)
            stream.write(b"\x1e" + json.dumps(feature).encode() + b"\n")
    receipt = db(name, "add", "input", name, batch)
    assert receipt["rejected"] == rejected, receipt
    assert db(name, "audit")["live"] == len(rows) - rejected
    return db(name, "inspect")


def segment(name, inv):
    key = inv["entries"][0]["file"]["key"]
    return f"{name}/sphere.{inv['directory']}.{key}"


def nearest(k, where=None):
    q = dict(nearest=dict(path=["v"], vector=[0, 0], k=k))
    if where is not None:
        q["where"] = where
    return q


def ordinals(result):
    return [m["ordinal"] for m in result["matches"]]


def partial_schemas():
    for settings in [
        declaration([string], 3071), declaration([vector, vector]), declaration([number]),
        declaration([]), declaration([string, string]),
        declaration([vector], numeric=dict(paths=[["v", "x"]])),
        declaration([dict(vector, dimension=65537)]), declaration([dict(vector, dimension=0)]),
        declaration([dict(string, path=["g", "x"])], groups=[group]),
        declaration([string], groups=[group, dict(group, path=["z"])]),
    ]:
        (work / "settings").write_text(json.dumps(settings))
        run("init", "invalid", "settings", reject=True)

    # Exactly the fixed charge is a legal declaration but no parent fits.
    load("full", declaration([vector], 3072), [{}, dict(v=[0, 0])], rejected=2)
    assert not db("full", "verify", request=nearest(1))["matches"]

    rows = [{}, dict(v=[0, 0]), dict(v=[3, 4]), dict(v=[None, 0]),
            dict(v=[[0, 0]]), dict(v=None), dict(v="x")]
    inv = load("vectors", declaration([vector]), rows, rejected=4)
    path = segment("vectors", inv)
    assert one("audit", path)["rows"] == one("inspect", path)["rows"] == 3
    assert [f["properties"] for f in run("dump", path)] == rows[:3]
    cap = dict(center=[0, 0], radians=math.pi)
    assert run("verify", path, request=dict(cap, path=["v"], eq=3), reject=True) == "vector_leaf"
    assert ordinals(db("vectors", "query", request=nearest(2))) == [2, 3]

    settings = declaration([], groups=[group])
    load("children", settings, [{}, dict(g=[]), dict(g=[{}]), dict(g=[dict(b="")])], batch=2)
    any_row = dict(exists=[dict(path=["g"], any=True)])
    for step in ("before", "after"):
        if step == "after":
            db("children", "merge")
            db("children", "audit")
        assert ordinals(db("children", "verify", request=any_row)) == [3, 4]

    settings = declaration([string, number], numeric=dict(paths=[["p", "n"]]))
    rows = [dict(s="", p=dict(n=0)), dict(s="💡", p=dict(n=9007199254740993)),
            dict(p=[dict(n=0)]), dict(p=None), dict(p=dict(n=[1])), dict(s=["x"]),
            dict(s=None), None]
    inv = load("roots", settings, rows, rejected=5)
    path = segment("roots", inv)
    for key, value, total in [(["s"], "", 1), (["s"], "💡", 1),
                              (["p", "n"], 9007199254740993, 1),
                              (["p", "n"], 9007199254740992, 0)]:
        q = dict(cap, path=key, eq=value)
        assert one("query", path, request=q)["total"] == one("verify", path, request=q)["total"] == total
    print("declaration limits, vector-only, child-only, scalar-only and standalone readers passed")


def mixed_rows():
    rows = []
    for i in range(2107):
        props = dict(s=["", "a", "b"][i % 3], other=[None, 1, "a", 9], p=dict(n=i - 1053))
        if i % 4:
            props["v"] = [i % 11, 1]
        if i % 5:
            props["g"] = [{}, dict(a=i % 4, b="q"), dict(a=i % 3, b="")]
        rows.append(props)
    return rows


def parallel(rows):
    # "other" is an ordinary numeric path: heterogeneous arrays still match
    # null and strings, and distinct elements can satisfy distinct ranges.
    inv = load("mixed", config, rows)
    assert len(inv["entries"]) == 9
    assert run("db", "mixed", "query", request=dict(exists=[dict(path=["v"], any=True)]),
               reject=True) == "group_path"
    scope = {"path": ["g"], "all": [dict(child="a", gt=0, lte=2), dict(child="b", eq="q")]}
    where = dict(exists=[scope], exact=[dict(path=["s"], eq="a"), dict(path=["other"], eq=None),
                                        dict(path=["other"], eq="a")],
                 ranges=[dict(path=["p", "n"], gte=-7), dict(path=["other"], lte=1),
                         dict(path=["other"], gte=9)])
    queries = [where, nearest(15, where), nearest(0, where), nearest(2**64 - 1, where),
               nearest(2, dict(path=["s"], eq="absent"))]
    live = set(range(len(rows)))

    def check():
        ids = [i + 1 for i in sorted(live)
               if i % 5 and 0 < i % 4 <= 2 and i % 3 == 1 and i - 1053 >= -7]
        ranked = sorted(ids, key=lambda n: (((n - 1) % 11)**2 + 1, n))
        for workers in (1, 4):
            result = run("db", "mixed", "verify", "workers", workers, request=queries)
            assert len(result) == len(queries) and result[0]["total"] == len(ids)
            assert [ordinals(r) for r in result] == [ids[:100], ranked[:15], [], ranked, []]
            assert [m["distance"] for m in result[3]["matches"]] == [
                ((n - 1) % 11)**2 + 1 for n in ranked]
        return len(ids)

    assert check() == 142
    deleted = [i for i in sorted(live) if i % 7 == 0 or i % 31 == 1]
    db("mixed", "delete", request=[i + 1 for i in deleted])
    live.difference_update(deleted)
    assert check() == 117
    db("mixed", "merge")
    db("mixed", "gc", "apply")
    assert db("mixed", "audit")["live"] == len(live)
    assert check() == 117
    print("serial/parallel mixed scalar, legacy array, child range and vector selection passed")


def compose(rows):
    inputs = []
    for name, subset in [("left", rows[:5]), ("right", rows[5:10])]:
        inv = load(name, config, subset)
        inputs.append(dict(path=name, directory=inv["directory"], generation=inv["generation"]))
    req = dict(declaration=config, inputs=inputs)
    report = one("compose", "combined", request=req)
    one("publish", "combined", request={k: report[k] for k in ("directory", "checksum")})
    for count in (2, 1):
        if count == 1:
            db("combined", "merge")
        assert db("combined", "audit")["segments"] == count
        result = db("combined", "verify", request=nearest(20))
        assert ordinals(result) == [2, 3, 4, 6, 7, 8, 10]
    print("composed, rebased and merged column segments passed")


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    partial_schemas()
    features = mixed_rows()
    parallel(features)
    compose(features)

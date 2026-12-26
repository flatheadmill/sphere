"""Run with python3 tests/numeric.py PATH_TO_SPHERE."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
numbers = dict(paths=[["a"], ["a.b"], ["nested", "x"]])
text = dict(paths=[["label"]], analyzer="unicode18-v1", policy="osa-v1")
config = dict(numeric=numbers, text=text, distance=dict(radius_metres=6371000))
world = dict(center=[0, 0], radians=math.pi)


def call(*args, req=None, error=None):
    data = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = subprocess.run([exe, *map(str, args)], input=data, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, req, p)
        assert json.loads(p.stderr)["error"] == error, (args, req, p.stderr)
    else:
        assert not p.returncode, (args, req, p.stderr)
        return [json.loads(x) for x in p.stdout.splitlines()]


def db(*args, **kw):
    return call("db", directory, *args, **kw)


def load(name, rows, decl=config, batch=4):
    global directory
    directory = root / name
    settings.write_text(json.dumps(decl))
    call("init", directory, settings)
    with (root / "input").open("wb") as stream:
        for i, props in enumerate(rows):
            prop = props if isinstance(props, str) else json.dumps(props)
            prefix = '{"type":"Feature","id":"duplicate","geometry":{"type":"Point",'
            stream.write(b'\x1e' + (prefix + '"coordinates":[' + str(i % 90)
                         + ',0]},"properties":' + prop + '}\n').encode())
    receipt, = db("add", root / "input", "one", batch)
    db("audit")
    return receipt["rejected"]


def segment():
    inv, = db("inspect")
    item = inv["entries"][0]["file"]
    return directory / f"sphere.{inv['directory']}.{item['key']}"


def ordinals(result):
    return [m["ordinal"] for m in result["matches"]]


mixed = {"a": [5, [20, 5.0, "5", None, True, {"b": 12}]],
         "a.b": 77, "nested": [{"x": [12, 14]}, {"x": 19}]}


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    settings = root / "settings"
    for decl, error in [(dict(numeric=None), "directory_config"),
                        (dict(numeric=dict(paths=[])), "numeric_paths"),
                        (dict(numeric=dict(paths=[[]])), "numeric_path"),
                        (dict(numeric=dict(paths=[["a"], ["a"]])), "numeric_path")]:
        settings.write_text(json.dumps(decl))
        call("init", root / "bad", settings, error=error)

    for i, decl in enumerate([dict(numeric=numbers), config]):
        assert load(f"routing{i}", [mixed, {"a": 50}], decl) == 0
        assert (directory / "CURRENT").read_bytes()[:8] == b"SPHINV04"
        file = segment()
        assert file.read_bytes()[:8] == b"SPHERE04"
        queries = [dict(world, path=["a"], eq=x) for x in (5, 20, "5", None, True)]
        queries.extend([dict(world, path=["a.b"], eq=77), dict(world, path=["a", "b"], eq=12),
                        dict(world, path=["nested", "x"], eq=19), dict(world, path=["a"], eq=12)])
        expected = [[1]] * (len(queries) - 1) + [[]]
        for cmd in ["query", "verify"]:
            assert [ordinals(r) for r in db(cmd, req=queries)] == expected
            assert [r["ordinals"] for r in call(cmd, file, req=queries)] == expected

    assert load("failure", ['{"a":0e1000000001}', '{"a":1e-1000000001}',
                            '{"a":[5,1e1000000001]}', '{"a":17,"other":0e1000000001}']) == 3
    assert not ordinals(db("verify", req=dict(world, path=["a"], eq=5))[0])
    assert ordinals(db("verify", req=dict(world, path=["a"], eq=17))[0]) == [4]
    print("numeric configuration and equality checks passed")

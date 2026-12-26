"""Run with python3 tests/groups.py PATH_TO_SPHERE."""
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
tags = dict(path=["tags"], children=[dict(name=k, kind="string") for k in ["key", "value"]])
history = dict(path=["data", "history"], children=[dict(name="crop", kind="string"),
                                                  dict(name="year", kind="number")])
text = dict(paths=[["name"]], analyzer="unicode18-v1", policy="osa-v1")
config = dict(groups=[tags, history], numeric=dict(paths=[["size"]]), text=text,
              distance=dict(radius_metres=6371000))
world = dict(center=[0, 0], radians=math.pi)
school = dict(key="amenity", value="school")
split = [dict(key="amenity", value="cafe"), dict(key="name", value="school")]
corn = dict(year=2020, crop="corn")


def run(*args, req=None, error=None):
    data = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = subprocess.run([exe, *map(str, args)], input=data, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, req, p)
        assert json.loads(p.stderr)["error"] == error, (args, req, p.stderr)
        return
    assert not p.returncode, (args, req, p.stderr)
    return [json.loads(x.removeprefix(b'\x1e')) for x in p.stdout.splitlines()]


def db(*args, **kw):
    return run("db", directory, *args, **kw)


def load(name, rows, decl=config, batch=3, rejected=0):
    global directory
    directory = root / name
    settings.write_text(json.dumps(decl))
    run("init", directory, settings)
    with (root / "input").open("wb") as stream:
        for i, props in enumerate(rows):
            raw = props if isinstance(props, str) else json.dumps(props)
            feature = (f'{{"type":"Feature","geometry":{{"type":"Point","coordinates":[{i%90},0]}},'
                       f'"id":"duplicate","properties":{raw}}}')
            stream.write(b'\x1e' + feature.encode() + b'\n')
    receipt, = db("add", root / "input", "one", batch)
    assert receipt["rejected"] == rejected, receipt
    db("audit")


def segment():
    inv, = db("inspect")
    key = inv["entries"][0]["file"]["key"]
    return directory / f"sphere.{inv['directory']}.{key}"


def storage():
    for decl, error in [
        (dict(groups=[]), "groups"),
        (dict(groups=[dict(tags, path=[])]), "group_path"),
        (dict(groups=[dict(tags, children=[])]), "group_children"),
        (dict(groups=[dict(tags, children=tags["children"]*2)]), "group_child"),
        (dict(groups=[dict(tags, children=[dict(name="a", kind="text")])]), "group_child"),
        (dict(groups=[tags, tags]), "group_overlap"),
        (dict(groups=[history, dict(tags, path=["data"])]), "group_overlap"),
        (dict(config, numeric=dict(paths=[["tags", "key"]])), "group_overlap"),
        (dict(config, text=dict(text, paths=[["data"]])), "group_overlap"),
    ]:
        settings.write_text(json.dumps(decl))
        run("init", root / "bad", settings, error=error)

    bad = [dict(tags=x) for x in [None, {}, 1, [None], [[]], [school, dict(key=None)],
                                  [dict(value=3)], [dict(key=["a"])]]]
    bad += [dict(data=x) for x in [[], None, 1, [dict(history=[corn])]]]
    bad += [dict(tags=[school], data=dict(history=[corn, dict(year=x)]))
            for x in [None, True, [], "2020", {}]]
    bad.append('{"data":{"history":[{"year":0e1000000001}]}}')
    valid = [{}, dict(tags=[]), dict(tags=[{}]), dict(tags=[dict(key="", other=3)]),
             dict(data=dict(history=[dict(year=0)])), {"data.history": "literal"}, None]
    load("invalid", bad + valid, batch=100, rejected=len(bad))
    assert [x["properties"] for x in db("dump")] == valid
    assert (directory / "CURRENT").read_bytes()[:8] == b"SPHINV05"
    file = segment()
    assert file.read_bytes()[:8] == b"SPHERE05"
    run("audit", file)
    for cmd in ["query", "verify"]:
        for path in [["tags"], ["tags", "key"], ["data", "history", "year"]]:
            q = dict(world, path=path, eq=0)
            db(cmd, req=q, error="group_scope")
            run(cmd, file, req=q, error="group_scope")
        got, = db(cmd, req=dict(world, path=["data.history"], eq="literal"))
        assert got["total"] == 1
    # Delete an empty run, then runs which straddle several mask words.
    rows = [dict(tags=[school]*i, data=dict(history=[corn]*(i % 3)))
            for i in [0, 1, 63, 2, 65, 129, 0, 0, 130, 8]]
    load("many", rows)
    db("merge")
    db("audit")
    full = segment().read_bytes()
    dead = [1, 3, 4, 6, 7, 9]
    db("delete", req=dead)
    db("merge")
    db("audit")
    compact = segment().read_bytes()
    load("full", rows, batch=100)
    assert full == segment().read_bytes()
    load("holes", [False if i in dead else row for i, row in enumerate(rows, 1)],
         batch=100, rejected=len(dead))
    assert compact == segment().read_bytes()

    # Open checks the endpoints. Audit also checks the body.
    load("damage", [dict(tags=[school]), {}, {}, {}], dict(groups=[tags]))
    file = segment()
    data = bytearray(file.read_bytes())
    sizes = struct.unpack_from("<13Q", data, 64)
    offset = 280 + sum((n + 7) // 8 * 8 for n in sizes[:12])
    assert struct.unpack_from("<4I", data, offset+16) == (0, 1, 1, 1)
    struct.pack_into("<I", data, offset+20, 2)
    file.write_bytes(data)
    db("audit", error="section_checksum")
    db("merge", error="section_checksum")
    struct.pack_into("<I", data, offset+16, 1)
    file.write_bytes(data)
    db("inspect", error="group_bounds")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    settings = root / "settings"
    storage()
    print("group admission, boundaries and merge checks passed")

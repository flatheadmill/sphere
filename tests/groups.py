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
    assert file.read_bytes()[:8] == b"SPHERE15"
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

    # Swapping children changes the interpretation of every posting.
    load("normal", [dict(tags=[school])], dict(groups=[tags]))
    normal = segment().read_bytes()
    load("reverse", [dict(tags=[school])], dict(groups=[dict(tags, children=tags["children"][::-1])]))
    file = segment()
    assert len(normal) == file.stat().st_size
    file.write_bytes(normal)
    db("inspect", error="segment_config")

    # No terms are lost when a row is empty, but all later boundaries move.
    rows = [{}, dict(tags=[{}, {}]), {}, dict(tags=[school]), {}, dict(tags=[school, school]), {}]
    load("empty-rows", rows, dict(groups=[tags]), batch=10)
    db("delete", req=[2])
    db("merge")
    db("audit")
    compact = segment().read_bytes()
    got, = db("verify", req=has(same))
    assert [x["ordinal"] for x in got["matches"]] == [4, 6]
    load("empty-holes", [rows[0], False, *rows[2:]], dict(groups=[tags]), batch=10, rejected=1)
    assert compact == segment().read_bytes()

    # Open checks the endpoints. Audit also checks the body.
    load("damage", [dict(tags=[school]), {}, {}, {}], dict(groups=[tags]))
    file = segment()
    data = bytearray(file.read_bytes())
    sizes = struct.unpack_from("<15Q", data, 64)
    offset = 312 + sum((n + 7) // 8 * 8 for n in sizes[:14])
    assert struct.unpack_from("<4I", data, offset+16) == (0, 1, 1, 1)
    struct.pack_into("<I", data, offset+20, 2)
    file.write_bytes(data)
    db("query", req=has(any_row(tags)), error="group_bounds")
    db("audit", error="section_checksum")
    db("merge", error="section_checksum")
    struct.pack_into("<I", data, offset+16, 1)
    file.write_bytes(data)
    db("inspect", error="group_bounds")


def scope(group, *leaves):
    return dict(path=group["path"], all=leaves)


def any_row(group):
    return dict(path=group["path"], any=True)


def has(*scopes):
    return dict(exists=scopes)


key = dict(child="key", eq="amenity")
value = dict(child="value", eq="school")
year = dict(child="year", gte=2020, lt=2021)
crop = dict(child="crop", eq="corn")
same = scope(tags, key, value)
both = scope(history, year, crop)


def selection():
    data = [
        {}, dict(tags=[]), dict(tags=[{}]), dict(tags=[dict(key="")]),
        dict(tags=split, data=dict(history=[dict(year=2020, crop="wheat"), dict(year=2021, crop="corn")])),
        dict(tags=[school], data=dict(history=[corn])), dict(tags=[]),
        dict(tags=[school, school], data=dict(history=[corn, corn, dict(year=0)])),
        dict(data=dict(history=[{}])), dict(data=dict(history=[dict(year=2020)])),
        dict(data=dict(history=[dict(crop="corn")])),
        dict(data=dict(history=[dict(year=9007199254740993)])), {},
    ]
    rows = [dict(p, size=i, name="parks" if i == 5 else "park")
            for i, p in enumerate(data, 1)]
    load("selectors", rows)
    queries = [
        (has(any_row(tags)), [3, 4, 5, 6, 8]),
        (has(any_row(history)), [5, 6, 8, 9, 10, 11, 12]),
        (has(scope(tags, dict(child="key", eq=""))), [4]),
        (has(same), [6, 8]),
        (has(scope(tags, value, key, value)), [6, 8]),
        (has(scope(tags, key), scope(tags, value)), [5, 6, 8]),
        (has(both), [6, 8]),
        (has(scope(history, year), scope(history, crop)), [5, 6, 8]),
        (has(scope(history, dict(child="year", eq=0))), [8]),
        (has(scope(history, dict(child="year", eq=2020.0))), [5, 6, 8, 10]),
        (has(scope(history, dict(child="year", gte=2020), dict(child="year", lt=2021))),
         [5, 6, 8, 10]),
        (has(scope(history, dict(child="year", gte=2020), dict(child="year", lt=2020))), []),
        (has(scope(history, dict(child="year", gt=9007199254740992))), [12]),
        (has(scope(history, dict(child="year", gt=100, lt=101))), []),
        (has(same, both), [6, 8]),
        (has(same, scope(history, dict(child="year", lte=0))), [8]),
        (dict(has(same), center=[5, 0], radians=0.001), [6]),
    ]
    words = dict(path=["name"], analyzer="unicode18-v1", query="park", edits="osa-v1",
                 max_candidates=1, max_expansions=2)
    combined = dict(has(same, both), text=words, path=["name"], eq="park",
                    range=dict(path=["size"], gte=6), center=[5, 0], radians=0.001)
    queries.append((combined, [6]))
    for step in ["split", "merged", "masked", "compact"]:
        if step in ["merged", "compact"]:
            db("merge")
        if step == "masked":
            db("delete", req=[1, 6, 10])
        db("audit")
        deleted = {1, 6, 10} if step in ["masked", "compact"] else set()
        for cmd in ["query", "verify"]:
            answers = db(cmd, req=[q for q, want in queries])
            assert len(answers) == len(queries)
            for (q, want), answer in zip(queries, answers):
                expected = [i for i in want if i not in deleted]
                got = [x["ordinal"] for x in answer["matches"]]
                assert got == expected and answer["total"] == len(expected), (step, q, answer)
            stats, = answers[3]["exists"]
            assert stats["observations"] == (2 if step == "compact" else 3)
            assert stats["parents"] == (1 if step == "compact" else 2)
            assert stats["live_rows"] == (1 if deleted else 2)
            assert answers[-1]["text"]["candidates"] == (0 if deleted else 1)
        db("query", req=dict(has(scope(tags, dict(child="key", eq="absent"))),
                             text=dict(words, max_expansions=1)), error="text_expansions")
        for drive in ["left", "right"]:
            near = dict(drive=drive, relation="within", distance=dict(unit="deg", value=2.1))
            q = dict(near, left=has(same), right=has(both))
            a, b = db("join", req=[q, dict(near, left=has(same))])
            assert a["total"] == (0 if deleted else 2)
            assert b["total"] == (0 if deleted else 1)
            assert a["left_exists"][0]["live_rows"] == a["right_exists"][0]["live_rows"] == (1 if deleted else 2)
            q["left"]["text"] = words
            if not deleted:
                db("join", req=q, error="text_candidates")
                db("join", req=dict(q, right=has(scope(history, dict(child="year", gt=99999, lt=100000)))),
                   error="text_candidates")
            db("join", req=dict(q, right=has(scope(history, dict(child="year", gt=1, lt=0)))),
               error="range_inverted")
    db("delete", req=[i for i in range(1, len(rows)+1) if i not in deleted])
    db("merge")
    db("audit")
    empty, = db("inspect")
    assert not empty["entries"]
    assert db("verify", req=has(same, both))[0]["total"] == 0


def invalid():
    load("empty", [])
    for req, err in [
        (has(), "exists"), (has(dict(path=["tags"], any=False)), "scope"),
        (has(dict(same, any=True)), "scope"), (has(scope(tags)), "scope"),
        (has(dict(same, path=["unknown"])), "group_path"),
        (has(scope(tags, dict(child="no", eq="a"))), "child"),
        (has(scope(tags, dict(child="key", eq=3))), "child_string"),
        (has(scope(tags, dict(child="key", gt=1))), "child_range"),
        (has(scope(history, dict(child="year", eq="2020"))), "child_number"),
        (has(scope(history, dict(child="year", gt=2, lte=1))), "range_inverted"),
        (has(scope(history, dict(child="year", eq=1, lt=2))), "child_members"),
        (has(scope(history, dict(child="year", gt="1"))), "range_bound"),
        (has(scope(history, dict(child="year", gte=1, gt=2))), "range_members"),
    ]:
        db("query", req=req, error=err)
        db("join", req=dict(left=has(same), right=req, relation="intersects"), error=err)
    load("older", [{}], dict(text=text))
    db("query", req=has(same), error="groups_unconfigured")


def exact_decimals():
    values = ["-1.201", "-1.2", "-0", "0.0", "1e-400", "1e400", "1e1000000000"]
    rows = ['{"data":{"history":[{"year":' + v + '}]}}' for v in values]
    load("decimal", rows, dict(groups=[history]))
    for step in ["split", "merged"]:
        if step == "merged":
            db("merge")
        for v, want in [("lt:-1.2", [1]), ("eq:0", [3, 4]), ("lte:1e-400", [1, 2, 3, 4, 5]),
                        ("gt:1e400", [7]), ("eq:10e399", [6])]:
            op, bound = v.split(":")
            body = json.dumps(has(scope(history, dict(child="year", **{op: "BOUND"}))))
            req = body.replace('"BOUND"', bound).encode()
            got, = db("verify", req=req)
            assert [x["ordinal"] for x in got["matches"]] == want


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    settings = root / "settings"
    storage()
    selection()
    invalid()
    exact_decimals()
    print("group admission, projection, joins, text limits and merge checks passed")

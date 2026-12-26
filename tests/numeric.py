"""Run with python3 tests/numeric.py PATH_TO_SPHERE."""
from decimal import Decimal
import json
import math
import operator
import struct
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


def interval(path=("a",), **kw):
    return dict(range=dict(path=path, **kw))


def counters(answer):
    return tuple(answer["range"][k] for k in ("values", "postings", "live_rows"))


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
        rows = [mixed, {"a": 50}, {"nested": {"x": 99}}]
        assert load(f"routing{i}", rows, decl) == 0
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
            ends = [interval(["a.b"], gte=77), interval(["a.b"], lte=77)]
            assert [ordinals(r) for r in db(cmd, req=ends)] == [[1], [1]]

    assert load("failure", ['{"a":0e1000000001}', '{"a":1e-1000000001}',
                            '{"a":[5,1e1000000001]}', '{"a":17,"other":0e1000000001}']) == 3
    assert not ordinals(db("verify", req=dict(world, path=["a"], eq=5))[0])
    assert ordinals(db("verify", req=dict(world, path=["a"], eq=17))[0]) == [4]

    # Neither half of an interval can be satisfied by a different
    # element, even though distinct conditions can use different elements.
    assert load("repeated", [mixed, {"a": [5, 12]}, {}, {"a": "12"}]) == 0
    for cmd in ["query", "verify"]:
        got, = db(cmd, req=interval(gt=5, lt=20))
        assert ordinals(got) == [2]
        got, = db(cmd, req=interval(gte=5, lte=20))
        assert ordinals(got) == [1, 2]
        assert counters(got) == (3, 4, 2)
        for value in (5, "5", True, None):
            q = dict(interval(gt=12), path=["a"], eq=value)
            assert ordinals(db(cmd, req=q)[0]) == [1]
        assert ordinals(db(cmd, req=interval(["a.b"], gte=77))[0]) == [1]
        assert ordinals(db(cmd, req=interval(["nested", "x"], gt=13, lt=15))[0]) == [1]
        assert ordinals(db(cmd, req=interval(gt=20))[0]) == []
    db("delete", req=[2])
    before, = db("verify", req=interval(gt=5, lt=20))
    assert counters(before) == (1, 1, 0)
    db("merge")
    after, = db("verify", req=interval(gt=5, lt=20))
    assert counters(after) == (0, 0, 0)
    assert before["total"] == after["total"] == 0
    db("audit")

    values = ["-999999999999999999999999999999", "-9007199254740993", "-9007199254740992",
              "-10", "-2", "-1.23", "-1.201", "-1.2", "-0.1", "-0.01", "-1e-1000000000",
              "-0", "0e1000000000", "0.00", "0.01e-1000000000", "1e-400", "0.1", "0.1001",
              "0.105", "1", "1." + "0"*400 + "1", "10", "1e1", "1.23", "3308", "3.308e3",
              "9007199254740992", "9007199254740993", "999999999999999999999999999999",
              "1e400", "1e1000000000", "10e1000000000"]
    rows = ['{"a":[' + v + ',' + v + ']}' for v in values]
    assert load("numbers", rows, batch=7) == 0
    deleted = {1, 13, 17, 24, 26}
    for step in ["split", "merged", "masked", "compacted"]:
        if step == "merged":
            db("merge")
            full = segment().read_bytes()
        if step == "masked":
            db("delete", req=sorted(deleted))
        if step == "compacted":
            db("merge")
            compact = segment().read_bytes()
        db("audit")
        skip = deleted if step in ["masked", "compacted"] else set()
        requests, expected = [], []
        for raw in values:
            for op, test in [("lt", operator.lt), ("lte", operator.le),
                             ("gt", operator.gt), ("gte", operator.ge), ("eq", operator.eq)]:
                if op == "eq":
                    req = '{"path":["a"],"eq":' + raw + ',"center":[0,0],"radians":3.141592653589793}'
                else:
                    req = '{"range":{"path":["a"],"' + op + '":' + raw + '}}'
                requests.append(req)
                expected.append([i for i, v in enumerate(values, 1)
                                 if i not in skip and test(Decimal(v), Decimal(raw))])
        raw = ("[" + ",".join(requests) + "]").encode()
        for cmd in ["query", "verify"]:
            answers = db(cmd, req=raw)
            assert len(answers) == len(expected)
            for request, result, want in zip(requests, answers, expected):
                assert ordinals(result) == want and result["total"] == len(want), (request, result, want)
        for q in [interval(gt=10, lte=10), interval(gte=10, lt=10),
                  interval(gt=10, lt=10), interval(gt=9007199254740993, lt=9007199254740994)]:
            assert counters(db("query", req=q)[0]) == (0, 0, 0)
        got, = db("query", req=b'{"range":{"path":["a"],"gte":10,"lte":1e1},"limit":1}')
        assert got["total"] == 2 and ordinals(got) == [22]
        assert counters(got) == (1, 2, 2)
    assert load("whole", rows, batch=100) == 0 and full == segment().read_bytes()
    holes = ["false" if i in deleted else row for i, row in enumerate(rows, 1)]
    assert load("holes", holes, batch=100) == len(deleted)
    assert compact == segment().read_bytes()

    for bad, error in [(interval(), "range_members"), (interval(gt=1, gte=2), "range_members"),
                       (interval(lt=1, lte=2), "range_members"), (interval(le=1), "range_members"),
                       (interval(gte=True), "range_bound"), (interval(lt="12"), "range_bound"),
                       (interval(gte=None), "range_bound"), (interval(["a", "b"], gt=0), "range_path"),
                       (interval(gte=9007199254740993, lte=9007199254740992), "range_inverted"),
                       (b'{"range":{"path":["a"],"lt":1e1000000001}}', "number_exponent"),
                       (b'{"range":{"path":["a"],"gt":-0e-1000000001}}', "number_exponent"),
                       (b'{"range":{"path":["a"],"lt":0,"lt":1}}', "duplicate_key")]:
        db("query", req=bad, error=error)
    assert load("old", [{"a": 1}], dict(text=text)) == 0
    db("query", req=interval(gte=0), error="range_path")

    # Text expansions count live words even in a segment where there
    # is no eligible number. The range only reduces the candidate rows.
    words = dict(path=["label"], analyzer="unicode18-v1", query="park", edits="osa-v1",
                 max_candidates=1, max_expansions=2)
    rows = [dict(a=v, label=label) for v, label in [(0, "park"), (1, "park"), (2, "parks")]]
    rows.append(dict(a=-1, label="stone"))
    assert load("compose", rows, batch=1) == 0
    for step in ["split", "merged", "masked", "compacted"]:
        if step == "masked":
            db("delete", req=[4])
        if step in ["merged", "compacted"]:
            db("merge")
        stone = dict(center=[3, 0], radians=0.001, path=["a"], eq=-1)
        a, b = db("verify", req=[stone, dict(stone, **interval(gte=-1))])
        expected = [4] if step in ["split", "merged"] else []
        assert ordinals(a) == ordinals(b) == expected
        q = dict(interval(gte=1, lte=1), text=words)
        r, = db("verify", req=q)
        assert ordinals(r) == [2]
        assert r["text"]["candidates"] == 1 and r["text"]["expansions"] == 2
        db("query", req=dict(interval(gte=1), text=words), error="text_candidates")
        db("query", req=dict(interval(gt=1, lt=1), text=dict(words, max_expansions=1)),
           error="text_expansions")
        q = dict(interval(gte=1), center=[1, 0], radians=0.001)
        r, = db("verify", req=q)
        assert ordinals(r) == [2] and 0 < r["range"]["geometry_decodes"] <= 2
        r, = db("verify", req=dict(q, text=words))
        assert ordinals(r) == [2] and r["text"]["candidates"] == 1
        for drive in ["left", "right"]:
            near = dict(drive=drive, relation="within", distance=dict(unit="deg", value=1.5))
            join = dict(near, left=interval(gte=0, lte=1), right=interval(gte=1))
            got, same, exact = db("join", req=[join, dict(near, left=interval(gte=0)),
                                              dict(near, left=dict(path=["a"], eq=-1),
                                                   right=interval(gte=0))])
            assert exact["total"] == len(expected)
            for result in [got, same]:
                assert [(x["left"]["ordinal"], x["right"]["ordinal"])
                        for x in result["matches"]] == [(1, 2), (2, 3)]
            assert got["left_range"]["live_rows"] == got["right_range"]["live_rows"] == 2
            join["left"]["text"] = words
            db("join", req=join, error="text_candidates")
            db("join", req=dict(join, right=interval(gt=100)), error="text_candidates")
            db("join", req=dict(join, right=interval(gt=2, lt=1)), error="range_inverted")
    # Reordering declared paths must not change the meaning of a stored field number.
    first = dict(numeric=dict(paths=[["a"], ["b"]]))
    second = dict(numeric=dict(paths=[["b"], ["a"]]))
    assert load("ab", [{"a": 1}], first) == 0
    ab = segment().read_bytes()
    assert load("ba", [{"a": 1}], second) == 0
    path = segment()
    assert len(ab) == path.stat().st_size
    path.write_bytes(ab)
    db("inspect", error="segment_config")
    db("merge", error="segment_config")

    # The last byte of a positive ordered key must be its terminator.
    assert load("badkey", [{"a": 1}, {"a": 2}], first, batch=1) == 0
    path = segment()
    data = bytearray(path.read_bytes())
    sizes = struct.unpack_from("<11Q", data, 64)
    start = 248 + sum((size + 7) // 8 * 8 for size in sizes[:7])
    length, = struct.unpack_from("<Q", data, start)
    assert data[start+8] == 7 and data[start+7+length] == 0
    data[start+7+length] = 1
    path.write_bytes(data)
    db("query", req=interval(gt=0), error="numeric_key")
    db("audit", error="section_checksum")
    db("merge", error="section_checksum")
    print("numeric routing, decimal order, bounds, masks, merge and selection checks passed")

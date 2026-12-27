"""Run with python3 tests/lifecycle.py PATH_TO_SPHERE."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
world = dict(center=[0, 0], radians=math.pi, limit=1000)


def run(*args, request=None, ok=True):
    r = subprocess.run([exe, *map(str, args)], capture_output=True,
                       input=json.dumps(request).encode(), timeout=15)
    assert (r.returncode == 0 if ok else r.returncode in (1, 2)), (args, r)
    return r


def db(*args, **kw):
    return json.loads(run("db", directory, *args, **kw).stdout)


def reject(*args, **kw):
    r = run("db", directory, *args, ok=False, **kw)
    assert not r.stdout
    return r.stderr


def point(i):
    f = dict(type="Feature", properties={"which": i, "shared": [True, True]},
             geometry=dict(type="Point", coordinates=[i % 3, 0]))
    if i % 3:
        f["id"] = 42
    return b"\x1e" + json.dumps(f).encode() + b"\n"


def artifact(a):
    return directory / f"sphere.{nonce}.{a['key']}"


def check(expected):
    result = db("verify", request=world)
    assert [m["ordinal"] for m in result["matches"]] == expected
    assert result["total"] == sum(s["total"] for s in result["segments"]) == len(expected)
    assert db("audit")["live"] == len(expected)
    return result["matches"]


with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp) / "index"
    source = Path(tmp) / "input"
    nonce = json.loads(run("init", directory).stdout)["directory"]
    run("init", directory, ok=False)
    check([])
    assert db("audit", "physical") == db("audit")
    assert b"usage" in reject("audit", "invalid")
    assert not db("merge")["changed"]
    empty = Path(tmp) / "empty"
    empty.touch()
    clean = db("add", empty, "empty")
    assert clean["records"] == clean["log"]["key"] == 0
    assert db("add", empty, "empty") == clean
    bad = b"\x1e?\n"
    data = point(1) + point(2) + bad + b"".join(map(point, range(3, 8)))
    source.write_bytes(data)
    add = ("db", directory, "add", source, "one", 2)
    first = run(*add)
    assert json.loads(first.stderr)["ordinal"] == 3
    assert json.loads(first.stdout)["points"] == 7
    initial = db("inspect")
    a, b, c, d = [e["file"]["key"] for e in initial["entries"]]
    hits = check([1, 2, 4, 5, 6, 7, 8])
    assert [h.get("id") for h in hits[:3]] == [42, 42, None]
    assert hits[2] == dict(segment=b, row=0, ordinal=4)
    for limit in [0, 1, 3, 6, 8]:
        r = db("query", request=dict(world, limit=limit))
        assert r["total"] == 7 and r["matches"] == hits[:limit]
    reject("add", source, "one", 3)
    reject("add", source, "one", 2, 1000)
    source.write_bytes(data.replace(b"42", b"43"))
    reject("add", source, "one", 2)
    source.write_bytes(data)
    for keys in [(a, c), (a, a), (b, a), (99,)]:
        reject("merge", *keys)
    for invalid in [0, 9, {"segment": b, "row": 1}, {"segment": a, "row": 0, "id": 42}]:
        reject("delete", request=[1, invalid])
    assert db("inspect") == initial
    assert db("delete", request=[3, 4, 4, dict(segment=c, row=0)])["deleted"] == 2
    assert db("delete", request=[4, 5])["deleted"] == 0
    check([1, 2, 6, 7, 8])
    assert db("verify", request=dict(world, path=["which"], eq=4))["total"] == 0
    assert db("verify", request=dict(world, path=["shared"], eq=True))["total"] == 5
    assert run("db", directory, "dump", "physical").stdout.count(b"\x1e") == 7
    assert run("db", directory, "dump").stdout.count(b"\x1e") == 5
    assert db("merge", b, c)["rows"] == 1
    assert b"retired_segment" in reject("delete", request=[1, dict(segment=b, row=0)])
    reject("merge", b, c)
    current = check([1, 2, 6, 7, 8])
    assert current[:2] == hits[:2] and current[-2:] == hits[-2:]
    assert current[2]["row"] == 0 and current[2]["segment"] not in [a, b, c, d]
    assert db("delete", request=[3, 4, 5])["deleted"] == 0
    assert db("delete", request=[1, 8])["deleted"] == 2
    check([2, 6, 7])

    # A bad inventory or a wrong reference must stop collection as well
    # as queries. Keep every referenced file, not just the first match.
    inv = db("inspect")
    assert db("audit") == db("audit", "physical") == dict(
        generation=inv["generation"], segments=3, physical=5, live=3)
    files = [artifact(e["file"]) for e in inv["entries"]]
    masks = [artifact(e["mask"]) for e in inv["entries"] if e["deleted"]]
    log = artifact(inv["receipts"][-1]["log"])
    for path, other in [(directory / "CURRENT", None), (files[-1], files[0]),
                        (masks[-1], masks[0]), (log, None)]:
        saved = path.read_bytes()
        path.unlink()
        reject("query", request=dict(world, limit=0))
        reject("audit")
        path.write_bytes(saved[:-1])
        reject("query", request=world)
        reject("audit")
        path.write_bytes(other.read_bytes() if other else b"?" + saved[1:])
        reject("query", request=world)
        reject("audit")
        reject("audit", "physical")
        names = set(directory.iterdir())
        reject("gc", "apply")
        assert set(directory.iterdir()) == names
        path.write_bytes(saved)
    # A rejection log is not scanned for a query. Replay and audit
    # must check its body before reporting it.
    saved = log.read_bytes()
    log.write_bytes(saved[:16] + b"!" + saved[17:])
    assert db("query", request=world)["total"] == 3
    assert b"receipt_checksum" in reject("audit")
    reject("add", source, "one", 2)
    log.write_bytes(saved)
    saved = files[-1].read_bytes()
    files[-1].write_bytes(saved[:232] + bytes([saved[232] ^ 1]) + saved[233:])
    assert b"section_checksum" in reject("audit")
    reject("merge")
    files[-1].write_bytes(saved)

    assert db("merge")["segments"] == 1
    assert not db("merge")["changed"]
    check([2, 6, 7])
    assert db("delete", request=[2, 6])["deleted"] == 2
    assert db("delete", request=[6, 7])["deleted"] == 1
    check([])
    assert db("audit")["physical"] == 3
    assert db("audit", "physical") == db("audit")
    assert db("merge")["segments"] == 0
    assert db("audit")["physical"] == 0
    assert db("add", source, "two", 2)["base"] == 8
    foreign = [directory / name for name in ["unrelated", "sphere.0.99",
               f"sphere.{nonce}.01", f"sphere.{nonce}.123.txt"]]
    for path in foreign:
        path.write_bytes(b"keep")
    garbage = db("gc")["unreferenced"]
    assert garbage and db("gc", "apply")["unreferenced"] == garbage
    assert all(path.read_bytes() == b"keep" for path in foreign)
    assert not db("gc")["unreferenced"]
    replay = run(*add)
    assert (replay.stdout, replay.stderr) == (first.stdout, first.stderr)
    check([9, 10, 12, 13, 14, 15, 16])

    # One record may consume more than the entire byte budget.
    source.write_bytes(bad + point(1) + bad)
    failed = run("db", directory, "add", source, "bad", 10, 5)
    assert json.loads(failed.stdout)["rejected"] == 3
    errors = [json.loads(x) for x in failed.stderr.splitlines()]
    assert [e["ordinal"] for e in errors] == [17, 18, 19]
    assert errors[1]["reason"] == "oversized_record"
    source.write_bytes(point(1) * 3)
    count = len(db("inspect")["entries"])
    assert db("add", source, "three", 10, len(point(1)))["points"] == 3
    assert len(db("inspect")["entries"]) == count + 3
    db("merge")
    check([9, 10, 12, 13, 14, 15, 16, 20, 21, 22])

    # Repeated cell and term keys span inputs and word boundaries.
    source.write_bytes(b"".join(map(point, range(300))))
    db("add", source, "many", 70)
    deleted = [23 + i for i in range(300) if i % 7 < 3 or i in (63, 64, 127)]
    db("delete", request=deleted)
    before = run("db", directory, "dump").stdout
    db("merge")
    assert run("db", directory, "dump").stdout == before
    assert db("verify", request=dict(world, path=["shared"], eq=True))["total"] == 310 - len(deleted)
    db("audit")

    # Input ordinals include batches with no accepted features, even
    # at the end of the last input. A later add starts after the gap.
    directory = Path(tmp) / "holes"
    nonce = json.loads(run("init", directory).stdout)["directory"]
    source.write_bytes(point(1) + bad + point(2) + bad)
    db("add", source, "holes", 1)
    assert db("delete", request=[2, 4])["deleted"] == 0
    left, right = [artifact(e["file"]) for e in db("inspect")["entries"]]
    x, y = left.read_bytes(), right.read_bytes()
    assert len(x) == len(y)
    left.write_bytes(y)
    right.write_bytes(x)
    reject("query", request=world)
    assert b"wrong_segment" in reject("audit")
    left.write_bytes(x)
    right.write_bytes(y)
    # A later length error precedes an earlier checksum error.
    left.write_bytes(x[:232] + bytes([x[232] ^ 1]) + x[233:])
    right.write_bytes(y[:-1])
    assert b"artifact_size" in reject("audit")
    right.write_bytes(y)
    assert b"section_checksum" in reject("audit")
    left.write_bytes(x)
    db("merge")
    assert db("inspect")["entries"][0]["end"] == 4
    assert db("add", source, "holes-again", 1)["base"] == 4
    logs = [artifact(r["log"]) for r in db("inspect")["receipts"]]
    x, y = [p.read_bytes() for p in logs]
    assert len(x) == len(y)
    logs[0].write_bytes(y)
    logs[1].write_bytes(x)
    reject("inspect")
    assert b"receipt_checksum" in reject("audit")
    logs[0].write_bytes(x)
    logs[1].write_bytes(y)
    check([1, 3, 5, 7])

    # A prefix and a multibyte suffix must compare in byte order in
    # both the single segment sorter and the merge heap.
    values = ["a", "ab", "a\u00ff", "a\u0080", "\u03bb", "a", "ab", "a\u0080"]
    source.write_bytes(b"".join(point(1).replace(b'"which": 1',
                             b'"which": ' + json.dumps(v).encode()) for v in values))
    before = set(directory.iterdir())
    assert db("add", source, "strings", 2)["log"]["key"] == 0
    assert len(set(directory.iterdir()) - before) == 4
    db("merge")
    db("audit")
    for v in set(values):
        assert db("verify", request=dict(world, path=["which"], eq=v))["total"] == values.count(v)
    print("lifecycle checks passed")

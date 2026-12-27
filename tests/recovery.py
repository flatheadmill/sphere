"""Run with python3 tests/recovery.py PATH_TO_BLOOD on a local POSIX volume."""
import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
blood = shutil.which(sys.argv[1])
request = json.dumps(dict(center=[0, 0], radians=math.pi)).encode()
add = ("add", "input", "first", "2")
delete = ("delete",)
merge = ("merge",)


def build():
    shutil.copytree(root / "src", work / "src")
    shutil.copy(root / "package.blood", work)
    shutil.copy(root / "tests/faults.blood", work / "src")
    shutil.copy(root / "tests/domain_twins.blood", work / "src")
    entry = work / "src/sphere.blood"
    original = entry.read_text()
    assert original.count("std.sys.Host, Quiet") == 1
    command = "} else { run(args)? }"
    assert original.count(command) == 1
    original = original.replace(command, r"""} else if args.len() == 4 && args[0] == "twins" {
                provide { std.tasks.PoolTasks } { check_twins(args[1], args[2], args[3])? }
                std.sys.Stdio.write_out("true\n")?
            } else { run(args)? }""")
    entry.write_text(original.replace("std.sys.Host, Quiet", "std.sys.Host, Faults, Pause"))
    for args in [("load", "."), ("build", "--release", "-o", "sphere")]:
        subprocess.run([blood, *args], cwd=work, check=True,
                       env=dict(os.environ, BLOOD_DB=str(work.parent / "db")))


def launch(args, payload=None, **extra):
    p = subprocess.Popen([work / "sphere", *args], cwd=work,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=dict(os.environ, **extra))
    if payload is not None:
        p.stdin.write(json.dumps(payload).encode())
    elif args[-1] == "join":
        p.stdin.write(b'{"left":{"path":["key"],"eq":1},"relation":"intersects"}')
    else:
        p.stdin.write(b"[2,3]" if args[-1] == "delete" else request)
    p.stdin.close()
    return p


def finish(p, ok=True):
    status = p.wait(timeout=10)
    out, err = p.stdout.read(), p.stderr.read()
    assert (status == 0 if ok else status in (1, 2)), (p.args, status, out, err)
    return json.loads(out) if ok else err


def db(*args, ok=True):
    return finish(launch(("db", directory, *args)), ok)


def check(expected, physical):
    result = db("verify")
    assert [m["ordinal"] for m in result["matches"]] == expected
    audit = db("audit")
    assert audit["live"] == len(expected) and audit["physical"] == physical


@contextlib.contextmanager
def paused(phase, *args, payload=None, **extra):
    # The test layer signals immediately before taking this lock.
    with (work / ".gate.lock").open("a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX)
        p = launch(args, payload=payload, STOP_AT=phase, GATE="gate", **extra)
        try:
            assert select.select([p.stderr], [], [], 10)[0], phase
            assert p.stderr.readline().strip() == phase.encode(), (phase, p.args)
            yield p
        finally:
            fcntl.flock(gate, fcntl.LOCK_UN)


def kill(p):
    p.kill()
    assert p.wait(timeout=10) < 0


def blocked(p):
    try:
        p.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        return
    raise AssertionError((p.args, p.returncode, p.stderr.read()))


def init():
    return finish(launch(("init", directory)))


def seed():
    init()
    db(*add)


def crash(op, phase):
    if op == add:
        init()
    else:
        seed()
        if op == merge:
            db(*delete)
    old = db("inspect")
    with paused(phase, "db", directory, *op) as p:
        kill(p)
    published = phase in ("after_rename", "published")
    assert db("inspect")["generation"] == old["generation"] + published
    if op == add and not published:
        check([], 0)
    elif (op == delete and not published) or op == add:
        check([1, 2, 3, 4], 4)
    else:
        check([1, 4], 2 if op == merge and published else 4)
    orphaned = db("gc")["unreferenced"]
    assert orphaned or published
    # No cleanup between the failed attempt and the retry.
    db(*op)
    assert db("inspect")["generation"] == old["generation"] + 1
    db("gc", "apply")
    assert not db("gc")["unreferenced"]
    check([1, 2, 3, 4] if op == add else [1, 4], 2 if op == merge else 4)
    print(op[0], phase, "new" if published else "old", "unreferenced", orphaned)


def composition():
    inputs = []
    for name in ("first-worker", "second-worker"):
        finish(launch(("init", name)))
        finish(launch(("db", name, "add", "input", name, "2")))
        inv = finish(launch(("db", name, "inspect")))
        inputs.append(dict(path=name, directory=inv["directory"], generation=inv["generation"]))
    req = dict(declaration=None, inputs=inputs)

    def prepare(name):
        report = finish(launch(("compose", name), req))
        return {k: report[k] for k in ("directory", "checksum")}

    def check_ready(name, key):
        assert finish(launch(("publish", name), key)) == key
        assert finish(launch(("db", name, "audit")))["live"] == 8
        assert not (work / (name + ".compose")).exists()

    for phase in ("mapped", "created", "written", "synced", "before_rename", "after_rename"):
        name = "copy-" + phase
        with paused(phase, "compose", name, payload=req) as p:
            kill(p)
        assert not (work / name).exists()
        if phase != "mapped":
            assert (work / (name + ".compose")).is_dir()
            finish(launch(("compose", name), req), ok=False)
        finish(launch(("publish", name), dict(directory=0, checksum=0)), ok=False)

    for flag, phase in (("SHORT_WRITE", "created"), ("FAIL_SYNC", "synced"),
                        ("FAIL_SYNC", "after_rename"), ("FAIL_SYNC", "published")):
        name = "fault-" + phase
        with paused(phase, "compose", name, payload=req) as p:
            (work / flag).touch()
        finish(p, ok=False)
        (work / flag).unlink()
        assert not (work / name).exists()

    for phase in ("before_init", "after_init"):
        name = "publish-" + phase
        key = prepare(name)
        with paused(phase, "publish", name, payload=key) as p:
            kill(p)
        assert (work / name).exists() == (phase == "after_init")
        check_ready(name, key)

    name = "uncertain-publication"
    key = prepare(name)
    with paused("after_init", "publish", name, payload=key) as p:
        (work / "FAIL_SYNC").touch()
    assert b"publication_uncertain" in finish(p, ok=False)
    assert b"publication_uncertain" in finish(launch(("publish", name), key), ok=False)
    (work / "FAIL_SYNC").unlink()
    check_ready(name, key)

    name = "competing-publisher"
    key = prepare(name)
    with paused("before_init", "publish", name, payload=key) as p:
        winner = finish(launch(("init", name)))
    finish(p, ok=False)
    finish(launch(("publish", name), key), ok=False)
    assert finish(launch(("db", name, "inspect"))) == winner

    # Once the reader pins are released, publication in a worker
    # cannot change the generation selected for the copy.
    name = "pinned"
    with paused("mapped", "compose", name, payload=req) as p:
        finish(launch(("db", "second-worker", "add", "input", "later")))
        (work / "first-worker").rename(work / "hidden")
    report = finish(p)
    check_ready(name, {k: report[k] for k in ("directory", "checksum")})
    print("composition recovery checks passed")


def twin_snapshots():
    settings = dict(columns=dict(budget=67108864, roots=[
        dict(path=["v"], kind="vector", dimension=2), dict(path=["s"], kind="string")]))
    (work / "twins-config").write_text(json.dumps(settings))
    feature = dict(type="Feature", properties=dict(s="yes", v=[1, 0]),
                   geometry=dict(type="Point", coordinates=[0, 0]))
    match = b"\x1e" + json.dumps(feature).encode() + b"\n"
    feature["properties"]["v"] = [0, 0]
    closest = b"\x1e" + json.dumps(feature).encode() + b"\n"
    feature["properties"]["s"] = "no"
    miss = b"\x1e" + json.dumps(feature).encode() + b"\n"
    (work / "twins-input").write_bytes((closest + match * 510 + miss) * 4)
    sources = []
    for name, first in [("twins-a", 1), ("twins-b", 2)]:
        finish(launch(("init", name, "twins-config")))
        finish(launch(("db", name, "add", "twins-input", "token", "512")))
        if name == "twins-a":
            shutil.copytree(work / name, work / "fork")
            finish(launch(("db", "fork", "delete"), list(range(512, 2049, 512))))
        finish(launch(("db", name, "delete"), list(range(first, 2049, 512))))
        inv = finish(launch(("db", name, "inspect")))
        assert [e["deleted"] for e in inv["entries"]] == [1] * 4
        sources.append([(work / name / f"sphere.{inv['directory']}.{e['file']['key']}").read_bytes()
                        for e in inv["entries"]])
    assert sources[0] == sources[1]
    with paused("mapped", "twins", "twins-a", "twins-b", "fork", BLOOD_THREADS="4") as p:
        finish(launch(("db", "twins-a", "delete"), list(range(2, 2049, 512))))
        gc = finish(launch(("db", "twins-a", "gc", "apply")))
        assert len(gc["unreferenced"]) == 4
    assert finish(p) is True
    print("equal segments, distinct masks and refreshed generations stay bound across workers")


def column_boundary():
    # No input/row boundary here. The first parent and its missing vector
    # fit exactly. Parent 2 cannot fit even alone. Parent 3 needs a fresh
    # batch and must NOT be included in the completed prefix.
    fixed = 2048 + 1024 * 3
    parent = 64 + 24 + 6 * (1 + 4 * 2) + 64 + 6 * (9 + 1 + 10) + 64 + 64 + 6 * 9
    config = dict(columns=dict(budget=fixed + parent, roots=[
        dict(path=["n"], kind="number"),
        dict(path=["v"], kind="vector", dimension=2)]),
        numeric=dict(paths=[["n"]]),
        groups=[dict(path=["g"], children=[dict(name="s", kind="string")])])
    (work / "column-config").write_text(json.dumps(config))
    def record(props):
        return b"\x1e" + json.dumps(dict(type="Feature", properties=props,
            geometry=dict(type="Point", coordinates=[1, 2]))).encode() + b"\n"
    first = record(dict(n=0, g=[{}]))
    large = record(dict(n=1, g=[{"s": "x"}]))
    last = record(dict(n=2, g=[dict(s="")], v=[0, 0]))
    (work / "column-input").write_bytes(first + large + last)
    results = []
    for name in ("continuous", "resumed"):
        finish(launch(("init", name, "column-config")))
        args = ("db", name, "add", "column-input", "token")
        if name == "resumed":
            with paused("batch_saved", *args) as p:
                kill(p)
            state = json.loads((work / name / "ADD").read_bytes()[16:])
            assert state["receipt"]["column_budget"] == fixed + parent
            active = finish(launch(("db", name, "status")))["active"]
            assert active["column_budget"] == fixed + parent
            assert state["offset"] == len(first + large)
            assert state["receipt"]["records"] == 2 and state["receipt"]["rejected"] == 1
            assert [(e["end"], e["rows"]) for e in state["entries"]] == [(2, 1)]
            assert finish(launch(("db", name, "inspect")))["live"] == 0
        p = launch(args)
        assert p.wait(timeout=10) == 0
        receipt, original = json.loads(p.stdout.read()), p.stderr.read()
        assert receipt["records"] == 3 and receipt["rejected"] == 1
        again = launch(args)
        assert again.wait(timeout=10) == 0
        assert json.loads(again.stdout.read()) == receipt
        errors = again.stderr.read()
        assert original == errors
        assert json.loads(errors) == dict(ordinal=2, reason="column_budget")
        inv = finish(launch(("db", name, "inspect")))
        assert [(e["base"], e["end"], e["rows"]) for e in inv["entries"]] == [(0, 2, 1), (2, 3, 1)]
        assert finish(launch(("db", name, "audit")))["live"] == 2
        found = finish(launch(("db", name, "verify"),
                             dict(range=dict(path=["n"], gte=0), features=True)))
        assert [m["ordinal"] for m in found["matches"]] == [1, 3]
        results.append((receipt, errors, inv["entries"], found["matches"]))
    assert results[0] == results[1]
    print("domain budget boundary, rejected parent and checkpoint replay passed")


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp) / "workspace"
    build()
    column_boundary()
    twin_snapshots()
    (work / "input").write_bytes(
        b'\x1e{"type":"Feature","properties":null,'
        b'"geometry":{"type":"Point","coordinates":[1,2]}}\n' * 4
    )
    composition()
    for phase in ["created", "before_init", "after_init"]:
        directory = "init-" + phase
        with paused(phase, "init", directory) as p:
            kill(p)
        if phase == "after_init":
            check([], 0)
        else:
            assert not (work / directory).exists()
            init()
        check([], 0)

    directory = "competing"
    with paused("before_init", "init", directory) as p:
        winner = init()
    finish(p, ok=False)
    assert db("inspect") == winner

    for op in [add, delete, merge]:
        for phase in ["created", "written", "synced", "before_rename", "after_rename", "published"]:
            directory = op[0] + "-" + phase
            crash(op, phase)

    directory = "uncertain"
    init()
    with (work / "input").open("ab") as f:
        f.write(b"\x1e?\n")
    with paused("after_rename", "db", directory, *add) as p:
        (work / "FAIL_SYNC").touch()
    assert b"publication_uncertain" in finish(p, ok=False)
    db(*add, ok=False)
    db("gc", "apply", ok=False)
    (work / "FAIL_SYNC").unlink()
    retry = launch(("db", directory, *add))
    assert retry.wait(timeout=10) == 0
    assert json.load(retry.stdout)["records"] == 5
    assert json.load(retry.stderr) == {"ordinal": 5, "reason": "invalid_json"}
    assert db("inspect")["generation"] == 2
    (work / "SHORT_WRITE").touch()
    db(*delete, ok=False)
    (work / "SHORT_WRITE").unlink()
    check([1, 2, 3, 4], 4)
    assert db("gc", "apply")["unreferenced"]

    directory = "writers"
    init()
    with paused("before_rename", "db", directory, *add) as first:
        second = launch(("db", directory, *add))
        blocked(second)
        check([], 0)
    assert finish(first) == finish(second)
    assert db("inspect")["generation"] == 2

    for phase in ["opening", "mapped"]:
        directory = "reader-" + phase
        seed()
        query = dict(center=[0, 0], radians=math.pi, features=True)
        with paused(phase, "db", directory, "verify", payload=query) as reader:
            db(*delete)
            db(*merge)
            gc = launch(("db", directory, "gc", "apply"))
            if phase == "opening":
                blocked(gc)
            else:
                assert finish(gc)["unreferenced"]
        original = finish(reader)
        assert original["total"] == 4
        assert [m["feature"]["geometry"]["coordinates"] for m in original["matches"]] == [[1, 2]] * 4
        if phase == "opening":
            assert finish(gc)["unreferenced"]
        check([1, 4], 2)

    # The audit has to finish on the old segments and both masks even
    # when collection removes all four names before the first check.
    for phase in ["opening", "mapped"]:
        directory = "audit-" + phase
        seed()
        db(*delete)
        inv = db("inspect")
        retired = sorted(e[k]["key"] for e in inv["entries"] for k in ["file", "mask"])
        files = [work / directory / f"sphere.{inv['directory']}.{k}" for k in retired]
        assert len(files) == 4 and all(path.exists() for path in files)
        with paused(phase, "db", directory, "audit") as reader:
            db(*merge)
            assert db("inspect")["generation"] == inv["generation"] + 1
            gc = launch(("db", directory, "gc", "apply"))
            if phase == "opening":
                blocked(gc)
                assert all(path.exists() for path in files)
            else:
                assert finish(gc)["unreferenced"] == retired
                assert not any(path.exists() for path in files)
        assert finish(reader) == dict(generation=inv["generation"], segments=2, physical=4, live=2)
        if phase == "opening":
            assert finish(gc)["unreferenced"] == retired
        check([1, 4], 2)

    # Lengths are checked under the pin, contents only after release.
    directory = "audit-damage"
    seed()
    db(*delete)
    inv = db("inspect")
    for item, reason in [(inv["receipts"][0]["log"], "receipt_checksum"),
                         (inv["entries"][0]["file"], "segment_header"),
                         (inv["entries"][1]["mask"], "wrong_mask")]:
        path = work / directory / f"sphere.{inv['directory']}.{item['key']}"
        saved = path.read_bytes()
        path.write_bytes(saved[:-1])
        p = launch(("db", directory, "audit"), STOP_AT="mapped", GATE="gate")
        assert json.loads(finish(p, ok=False)) == {"error": "artifact_size"}
        path.write_bytes(b"?" + saved[1:])
        with paused("mapped", "db", directory, "audit") as reader:
            blocked(reader)
        assert json.loads(finish(reader, ok=False)) == {"error": reason}
        path.write_bytes(saved)

    # Both sides of a join come from the same pinned generation.
    directory = "join-reader"
    source = work / "input"
    source.write_bytes(source.read_bytes().replace(b'"properties":null', b'"properties":{"key":1}'))
    seed()
    join = dict(left=dict(path=["key"], eq=1), relation="intersects", features=["left", "right"])
    with paused("mapped", "db", directory, "join", payload=join) as reader:
        db(*delete)
        db(*merge)
        assert db("gc", "apply")["unreferenced"]
    original = finish(reader)
    assert original["generation"] == 2 and original["total"] == 6
    for pair in original["matches"]:
        for role in ["left", "right"]:
            assert pair[role]["feature"]["properties"] == {"key": 1}
    current = db("join")
    assert current["generation"] == 4 and current["total"] == 1
    print("recovery checks passed")

    # The first record lacks a separator. The second batch has no
    # accepted rows and the last has no new rejections.
    point = (b'\x1e{"type":"Feature","properties":{"key":1},'
             b'"geometry":{"type":"Point","coordinates":[1,2]}}\n')
    bad = b"\x1e?\n"
    batches = [b"missing separator\n" + point, bad + bad, point + bad, point * 2]
    data = b"".join(batches)
    source.write_bytes(data)
    (work / "base").write_bytes(point)
    token = 'a"b'
    staged = ("add", "input", token, "2")

    def start():
        init()
        db("add", "base", "original")
        return db("inspect")

    def interrupt(phase, *operation):
        with paused(phase, "db", directory, *operation) as p:
            status = db("status")
            kill(p)
        assert db("status") == status
        return status["active"]

    def checkpoint():
        return json.loads((work / directory / "ADD").read_bytes()[16:])

    def artifact(key):
        return work / directory / f"sphere.{old['directory']}.{key}"

    def answers():
        p = launch(("db", directory, *staged))
        assert p.wait(timeout=10) == 0
        receipt = json.load(p.stdout)
        errors = p.stderr.read()
        assert [json.loads(x)["ordinal"] for x in errors.splitlines()] == [2, 4, 5, 7]
        check([1, 3, 6, 8, 9], 5)
        assert db("status") == dict(generation=old["generation"] + 1, active=None)
        assert not (work / directory / "ADD").exists()
        assert db("join")["total"] == 10
        entries = db("inspect")["entries"]
        files = [artifact(e["file"]["key"]).read_bytes() for e in entries]
        dump = subprocess.check_output([work / "sphere", "db", directory, "dump"], cwd=work)
        return receipt, errors, files, dump

    directory = "control"
    old = start()
    reference = answers()
    assert answers() == reference

    directory = "staged"
    old = start()
    root = work / directory
    assert interrupt("after_checkpoint", *staged)["offset"] == 0
    assert interrupt("staged_segment", *staged)["records"] == 0
    assert db("gc", "apply")["unreferenced"]
    progress = interrupt("batch_saved", *staged)
    assert progress["token"] == token and progress["records"] == 2
    assert progress["offset"] == len(batches[0])
    first = checkpoint()
    segment = artifact(first["entries"][0]["file"]["key"])
    log = artifact(first["receipt"]["log"]["key"])
    prefix = log.read_bytes()
    check([1], 1)
    assert db("inspect") == old
    for op in [("merge",), ("delete",), ("add", "base", "original"), ("add", "base", "different")]:
        assert b"add_active" in db(*op, ok=False)
    for op in [("abort",), ("gc", "unexpected")]:
        assert b"usage" in db(*op, ok=False)
    for op in [("abort", "wrong"), (*staged[:-1], "3"), (*staged, "1000")]:
        assert b"token_conflict" in db(*op, ok=False)

    assert interrupt("rejections", *staged) == progress
    assert log.read_bytes().startswith(prefix) and len(log.read_bytes()) > len(prefix)
    (work / "SHORT_LOG").touch()
    db(*staged, ok=False)
    (work / "SHORT_LOG").unlink()
    assert log.read_bytes() == prefix + b'{"o'
    assert checkpoint() == first
    for changed in [data[:-1], b"!" + data[1:], data[:-2] + b"!\n"]:
        source.write_bytes(changed)
        db(*staged, ok=False)
        assert log.read_bytes() == prefix + b'{"o'
    source.write_bytes(data)
    for path in [log, segment, root / "ADD"]:
        saved = path.read_bytes()
        for broken in [saved[:7], b"!" + saved[1:]]:
            path.write_bytes(broken)
            db(*staged, ok=False)
            assert path.read_bytes() == broken
            if path.name == "ADD":
                for op in [("status",), ("abort", token), ("gc", "apply"), ("delete",)]:
                    db(*op, ok=False)
            assert db("inspect") == old
        path.write_bytes(saved)

    # A staged point still has a leaf count. A good header must not
    # allow damage to the last section to survive a resumed add.
    saved = segment.read_bytes()
    assert saved[:8] == b"SPHERE11"
    sizes = struct.unpack_from("<10Q", saved, 64)
    at = 232 + sum((n + 7) // 8 * 8 for n in sizes[:9])
    segment.write_bytes(saved[:at] + b"!" + saved[at+1:])
    assert b"section_checksum" in db(*staged, ok=False)
    assert checkpoint() == first
    segment.write_bytes(saved)

    # Do not accept a good header on a changed rejection prefix.
    log.write_bytes(prefix[:-1] + b"!" + b"tail")
    db(*staged, ok=False)
    assert log.read_bytes().endswith(b"!tail")
    log.write_bytes(prefix + b"tail")
    assert interrupt("batch_saved", *staged)["records"] == 4
    assert checkpoint()["entries"] == first["entries"]
    assert interrupt("staged_segment", *staged)["records"] == 4
    assert db("gc", "apply")["unreferenced"]
    assert log.exists() and segment.exists()
    assert interrupt("trailer", *staged)["records"] == 6
    assert interrupt("batch_saved", *staged)["offset"] == len(data)
    assert db("inspect") == old
    assert interrupt("before_rename", *staged)["offset"] == len(data)
    assert interrupt("after_rename", *staged) is None
    assert (root / "ADD").exists()
    assert b"already_published" in db("abort", token, ok=False)
    assert answers() == reference

    for phase in ("before_clear", "after_clear"):
        directory = "completed-" + phase
        old = start()
        assert interrupt(phase, *staged) is None
        assert answers() == reference
        directory = "aborted-" + phase
        old = start()
        root = work / directory
        current_bytes = (root / "CURRENT").read_bytes()
        active = interrupt("batch_saved", *staged)
        key = checkpoint()["entries"][0]["file"]["key"]
        source.unlink()
        assert interrupt(phase, "abort", token) == (active if phase == "before_clear" else None)
        if phase == "before_clear":
            assert db("abort", token) == {"aborted": True}
        db("abort", token, ok=False)
        assert (root / "CURRENT").read_bytes() == current_bytes
        assert artifact(key).exists() and key in db("gc", "apply")["unreferenced"]
        assert not artifact(key).exists() and db("inspect") == old
        source.write_bytes(data)
        assert answers() == reference
        assert db("inspect")["entries"][1]["file"]["key"] == key

    directory = "all-bad"
    old = start()
    source.write_bytes(bad * 5)
    assert interrupt("batch_saved", *staged)["segments"] == 0
    assert db("gc", "apply")["unreferenced"] == []
    result = db(*staged)
    assert result["records"] == result["rejected"] == 5
    check([1], 1)

    directory = "empty"
    old = start()
    source.write_bytes(b"")
    assert interrupt("after_checkpoint", *staged)["records"] == 0
    assert db(*staged)["records"] == 0
    check([1], 1)

    # The second record begins at the first byte of a checksum block.
    directory = "block-limit"
    old = start()
    source.write_bytes(b"x" * (4 * 1024 * 1024) + point * 3)
    assert interrupt("batch_saved", *staged)["records"] == 2
    assert db(*staged)["records"] == 4
    check([1, 3, 4, 5], 4)

    directory = "byte-limit"
    old = start()
    source.write_bytes(point * 3)
    by_bytes = ("add", "input", token, "50", str(len(point)))
    assert interrupt("batch_saved", *by_bytes)["offset"] == len(point)
    assert db(*by_bytes)["records"] == 3
    check([1, 2, 3, 4], 4)
    print("staged add, rejection log, status, abort and retry checks passed")

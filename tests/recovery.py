"""Run with python3 tests/recovery.py PATH_TO_BLOOD on a local POSIX volume."""
import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import select
import shutil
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
    entry = work / "src/sphere.blood"
    original = entry.read_text()
    assert original.count("std.sys.Host, Quiet") == 1
    entry.write_text(original.replace("std.sys.Host, Quiet", "std.sys.Host, Faults, Pause"))
    for args in [("load", "."), ("build", "--release", "-o", "sphere")]:
        subprocess.run([blood, *args], cwd=work, check=True,
                       env=dict(os.environ, BLOOD_DB=str(work.parent / "db")))


def launch(args, **extra):
    p = subprocess.Popen([work / "sphere", *args], cwd=work,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=dict(os.environ, **extra))
    if args[-1] == "join":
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
def paused(phase, *args):
    # The test layer signals immediately before taking this lock.
    with (work / ".gate.lock").open("a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX)
        p = launch(args, STOP_AT=phase, GATE="gate")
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


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp) / "workspace"
    build()
    (work / "input").write_bytes(
        b'\x1e{"type":"Feature","properties":null,'
        b'"geometry":{"type":"Point","coordinates":[1,2]}}\n' * 4
    )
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
        with paused(phase, "db", directory, "verify") as reader:
            db(*delete)
            db(*merge)
            gc = launch(("db", directory, "gc", "apply"))
            if phase == "opening":
                blocked(gc)
            else:
                assert finish(gc)["unreferenced"]
        assert finish(reader)["total"] == 4
        if phase == "opening":
            assert finish(gc)["unreferenced"]
        check([1, 4], 2)
    # Both sides of a join come from the same pinned generation.
    directory = "join-reader"
    source = work / "input"
    source.write_bytes(source.read_bytes().replace(b'"properties":null', b'"properties":{"key":1}'))
    seed()
    with paused("mapped", "db", directory, "join") as reader:
        db(*delete)
        db(*merge)
        assert db("gc", "apply")["unreferenced"]
    original = finish(reader)
    assert original["generation"] == 2 and original["total"] == 6
    current = db("join")
    assert current["generation"] == 4 and current["total"] == 1
    print("recovery checks passed")

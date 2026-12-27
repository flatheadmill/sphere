"""Configured column publication and pinned-reader proof.

Run with python3 tests/domain_recovery.py PATH_TO_BLOOD on a POSIX volume.
Builds a private executable with the existing test-only fault/pause layers.
Use --storage-only while the nearest request is not yet wired; that run does
not establish the exact-scan acceptance conditions.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = {
    "columns": {"budget": 67108864, "roots": [
        {"path": ["kind"], "kind": "string"},
        {"path": ["size"], "kind": "number"},
        {"path": ["embedding"], "kind": "vector", "dimension": 2}]},
    "numeric": {"paths": [["size"]]},
    "groups": [{"path": ["history"], "children": [
        {"name": "crop", "kind": "string"},
        {"name": "year", "kind": "number"}]}],
}
QUERY = {"exists": [{"path": ["history"], "all": [
    {"child": "crop", "eq": "corn"}, {"child": "year", "eq": 2020}]}],
    "features": True, "limit": 100}
NEAREST = {"nearest": {"path": ["embedding"], "vector": [0, 0], "k": 3},
           "where": {"exists": QUERY["exists"]}}
PROPS = [
    {"kind": "parcel", "size": 1, "history": [
        {"crop": "corn", "year": 2019}, {"crop": "soy", "year": 2020}]},
    {"kind": "parcel", "size": 2, "embedding": [1, 0],
     "history": [{"crop": "corn", "year": 2020}]},
    {"kind": "", "size": 0, "embedding": [0, 0], "history": []},
    {"history": [{}]},
    {"kind": "parcel", "size": 5, "embedding": [-1, 0],
     "history": [{"crop": "corn", "year": 2020}]},
    {"kind": "parcel", "size": 6, "history": [
        {"crop": "corn", "year": 2020}, {"crop": "corn", "year": 2020}]},
]


def main():
    storage_only = sys.argv[2:] == ["--storage-only"]
    assert not sys.argv[2:] or storage_only, sys.argv[2:]
    blood = shutil.which(sys.argv[1])
    assert blood, sys.argv[1]
    with tempfile.TemporaryDirectory(prefix="sphere-domain-recovery-") as temp:
        work = Path(temp) / "work"
        work.mkdir()
        shutil.copytree(ROOT / "src", work / "src")
        shutil.copy(ROOT / "package.blood", work)
        shutil.copy(ROOT / "tests/faults.blood", work / "src")
        entry = work / "src/sphere.blood"
        original = entry.read_text()
        assert original.count("std.sys.Host, Quiet") == 1
        entry.write_text(original.replace("std.sys.Host, Quiet", "std.sys.Host, Faults, Pause"))
        for args in [("load", "."), ("build", "--release", "-o", "sphere")]:
            subprocess.run([blood, *args], cwd=work, check=True,
                           env=dict(os.environ, BLOOD_DB=str(Path(temp) / "compiler-db")))
        (work / "config.json").write_text(json.dumps(CONFIG))
        with (work / "input").open("wb") as stream:
            for i, props in enumerate(PROPS):
                feature = {"type": "Feature", "properties": props,
                           "geometry": {"type": "Point", "coordinates": [i, 0]}}
                if i % 2:
                    feature["id"] = "duplicate"
                stream.write(b"\x1e" + json.dumps(feature).encode() + b"\n")

        def launch(*args, request=None, **env):
            p = subprocess.Popen([work / "sphere", *map(str, args)], cwd=work,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=dict(os.environ, **env))
            p.stdin.write(json.dumps(request).encode())
            p.stdin.close()
            return p

        def finish(p, ok=True):
            p.wait(timeout=30)
            out, err = p.stdout.read(), p.stderr.read()
            assert (p.returncode == 0 if ok else p.returncode in (1, 2)), (p.args, out, err)
            return [json.loads(line.removeprefix(b"\x1e")) for line in out.splitlines()] if ok else err

        def run(*args, **kw):
            return finish(launch(*args, **kw))

        @contextlib.contextmanager
        def paused(phase, *args, **kw):
            with (work / ".gate.lock").open("a") as gate:
                fcntl.flock(gate, fcntl.LOCK_EX)
                p = launch(*args, STOP_AT=phase, GATE="gate", **kw)
                try:
                    assert select.select([p.stderr], [], [], 30)[0], (phase, args)
                    assert p.stderr.readline().strip() == phase.encode(), (phase, args)
                    yield p
                finally:
                    fcntl.flock(gate, fcntl.LOCK_UN)
                    if p.poll() is None:
                        # Caller consumes the result after release; no subprocess is orphaned.
                        try:
                            p.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            p.kill()
                            p.wait()
                            raise

        def init(name):
            run("init", name, "config.json")

        def add(name):
            return run("db", name, "add", "input", "one", "2")

        def check(name, expected, physical, live=None):
            result, = run("db", name, "verify", request=QUERY)
            assert [m["ordinal"] for m in result["matches"]] == expected, result
            for match in result["matches"]:
                assert match["feature"]["properties"] == PROPS[match["ordinal"] - 1]
            audit, = run("db", name, "audit")
            assert audit["physical"] == physical, audit
            assert audit["live"] == (physical if live is None else live), audit
            if storage_only:
                return
            ranked, = run("db", name, "verify", request=NEAREST)
            # Both eligible present vectors have distance 1. Ordinal 6 has no
            # vector; the zero vector at ordinal 3 fails the child predicate.
            assert [(m["ordinal"], m["distance"]) for m in ranked["matches"]] == [
                (ordinal, 1) for ordinal in (2, 5) if ordinal in expected], ranked

        init("old-reader")
        add("old-reader")
        with paused("mapped", "db", "old-reader", "verify", request=QUERY) as old:
            run("db", "old-reader", "delete", request=[2, 3])
            run("db", "old-reader", "merge")
            gc, = run("db", "old-reader", "gc", "apply")
            assert gc["unreferenced"], gc
        result, = finish(old)
        assert [m["ordinal"] for m in result["matches"]] == [2, 5, 6], result
        for match in result["matches"]:
            assert match["feature"]["properties"] == PROPS[match["ordinal"] - 1]
        check("old-reader", [5, 6], 4)
        print("old unqueried column reader survives delete, merge and collection")

        if not storage_only:
            init("old-vector-reader")
            add("old-vector-reader")
            before, = run("db", "old-vector-reader", "inspect")
            with paused("mapped", "db", "old-vector-reader", "verify", request=NEAREST) as old:
                run("db", "old-vector-reader", "delete", request=[2, 3])
                run("db", "old-vector-reader", "merge")
                gc, = run("db", "old-vector-reader", "gc", "apply")
                assert gc["unreferenced"], gc
            ranked, = finish(old)
            assert ranked["generation"] == before["generation"], ranked
            assert [(m["ordinal"], m["distance"]) for m in ranked["matches"]] == [(2, 1), (5, 1)]
            check("old-vector-reader", [5, 6], 4)
            print("old exact vector scan preserves eligibility and ties after collection")

        for phase in ("created", "written", "synced", "before_rename", "after_rename", "published"):
            name = "crash-" + phase
            init(name)
            before, = run("db", name, "inspect")
            with paused(phase, "db", name, "add", "input", "one", "2") as writer:
                writer.kill()
                assert writer.wait(timeout=30) < 0
            current, = run("db", name, "inspect")
            published = phase in ("after_rename", "published")
            assert current["generation"] == before["generation"] + published
            check(name, [2, 5, 6] if published else [], 6 if published else 0)
            first = add(name)
            assert add(name) == first
            check(name, [2, 5, 6], 6)
            run("db", name, "gc", "apply")
            print("column publication replay", phase)

        # Deletion changes the live snapshot without rewriting scalar/vector
        # slots. Merge changes physical row addresses and copies every sibling.
        for operation in ("delete", "merge"):
            for phase in ("created", "written", "synced", "before_rename", "after_rename", "published"):
                name = operation + "-" + phase
                init(name)
                add(name)
                if operation == "merge":
                    run("db", name, "delete", request=[2, 3])
                before, = run("db", name, "inspect")
                payload = [2, 3] if operation == "delete" else None
                with paused(phase, "db", name, operation, request=payload) as writer:
                    writer.kill()
                    assert writer.wait(timeout=30) < 0
                current, = run("db", name, "inspect")
                published = phase in ("after_rename", "published")
                assert current["generation"] == before["generation"] + published
                dead = operation == "merge" or published
                physical = 4 if operation == "merge" and published else 6
                check(name, [5, 6] if dead else [2, 5, 6], physical,
                      live=4 if dead else 6)
                # The old or new inventory must both be usable without cleanup.
                # Unlike add receipts, a second merge need not have the same
                # response: it is the stable content that must be unchanged.
                run("db", name, operation, request=payload)
                check(name, [5, 6], 4 if operation == "merge" else 6, live=4)
                run("db", name, "gc", "apply")
                check(name, [5, 6], 4 if operation == "merge" else 6, live=4)
                print("column snapshot replay", operation, phase)

        init("short-write")
        (work / "SHORT_WRITE").touch()
        try:
            finish(launch("db", "short-write", "add", "input", "one", "2"), ok=False)
        finally:
            (work / "SHORT_WRITE").unlink()
        check("short-write", [], 0)
        add("short-write")
        check("short-write", [2, 5, 6], 6)
        print("column short-write retry preserves whole-parent publication")


if __name__ == "__main__":
    main()

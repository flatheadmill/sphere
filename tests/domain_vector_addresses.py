"""Run against the integrated Domain Columns binary: python3 tests/domain_vector_addresses.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


if not __debug__:
    raise SystemExit("Run without -O; these checks require assertions.")
exe = Path(sys.argv[1]).resolve()


def run(*args, request=None):
    p = subprocess.run([exe, *map(str, args)], cwd=work, input=json.dumps(request).encode(),
                       capture_output=True, timeout=30)
    assert p.returncode == 0, (args, request, p.stderr)
    return json.loads(p.stdout) if p.stdout else None


def db(*args, **kw):
    return run("db", "index", *args, **kw)


def check(layout, deleted):
    # Rejections never take slots. Deletions keep slots until their segment merges.
    inv = db("inspect")
    entries = inv["entries"]
    assert len(entries) == len(layout)
    addresses = {}
    for entry, ordinals in zip(entries, layout):
        assert entry["rows"] == len(ordinals)
        for row, ordinal in enumerate(ordinals):
            addresses[ordinal] = (entry["file"]["key"], row)
    # The four trailing ones in ordinal 3 each round away after 2^54.
    # Summing them first would change the winner from ordinal 3 to 6.
    for filtered in (False, True):
        ranked = [i for i in (9, 3, 6, 11) if i not in deleted and not (filtered and i == 9)]
        for k in (1, 2, 10):
            request = dict(nearest=dict(path=["v"], vector=[0]*5, k=k))
            if filtered:
                request["where"] = dict(path=["kind"], eq="keep")
            expected = [dict(ordinal=i, distance=0 if i == 9 else 2**54,
                             segment=addresses[i][0], row=addresses[i][1]) for i in ranked[:k]]
            for op in ("query", "verify"):
                result = db(op, request=request)
                assert result["generation"] == inv["generation"]
                assert result["matches"] == expected, (op, request, expected, result)
    return [entry["file"]["key"] for entry in entries]


with tempfile.TemporaryDirectory(dir=".") as tmp:
    work = Path(tmp)
    roots = [dict(path=["kind"], kind="string"), dict(path=["v"], kind="vector", dimension=5)]
    (work / "settings").write_text(json.dumps(dict(columns=dict(budget=65536, roots=roots))))
    run("init", "index", "settings")
    vectors = {2: [], 3: [2**27, 1, 1, 1, 1], 6: [2**27, 0, 0, 0, 0],
               7: None, 9: [0]*5, 11: [-2**27, 0, 0, 0, 0]}
    with (work / "input").open("wb") as stream:
        for i in range(1, 13):
            props = dict(kind="skip" if i == 9 else "keep")
            if i in vectors:
                props["v"] = vectors[i]
            f = dict(type="Feature", properties=props, geometry=dict(type="Point", coordinates=[i, 0]))
            if i % 2:
                f["id"] = "duplicate"
            stream.write(b"\x1e" + json.dumps(f).encode() + b"\n")
    added = db("add", "input", "first", 4)
    assert added["rejected"] == 2, added
    split = [[1, 3, 4], [5, 6, 8], [9, 10, 11, 12]]
    check(split, set())
    deleted = {1, 5, 9}
    db("delete", request=sorted(deleted))
    keys = check(split, deleted)
    db("merge", *keys[:2])
    db("gc", "apply")
    check([[3, 4, 6, 8], split[2]], deleted)
    db("merge")
    db("gc", "apply")
    db("audit")
    check([[3, 4, 6, 8, 10, 11, 12]], deleted)
    print("48 public vector address and tie checks passed")

"""Run with python3 tests/composition.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
point = (b'\x1e{"type":"Feature","id":7,"properties":{"n":4},'
         b'"geometry":{"type":"Point","coordinates":[1,2]}}\n')
bad = b"\x1e?\n"


def run(*args, data=None, error=None):
    p = subprocess.run([exe, *map(str, args)], cwd=work, capture_output=True,
                       input=json.dumps(data).encode(), timeout=15)
    if error is not None:
        assert p.returncode in (1, 2) and not p.stdout, (args, p)
        assert error in p.stderr, p.stderr
        return
    assert p.returncode == 0, (args, p)
    return json.loads(p.stdout)


def inspect(name):
    return run("db", name, "inspect")


def source(name):
    inv = inspect(name)
    return dict(path=name, directory=inv["directory"], generation=inv["generation"])


def request(*names, config=None):
    return dict(declaration=config, inputs=list(map(source, names)))


def add(name, token, data, batch=13):
    (work / token).write_bytes(data)
    return run("db", name, "add", token, token, batch)


def artifact(name, inv, f):
    return work / name / f"sphere.{inv['directory']}.{f['key']}"


def identity(report):
    return {k: report[k] for k in ("directory", "checksum")}


def prepare(target, req):
    report = run("compose", target, data=req)
    assert not (work / target).exists()
    stage = target + ".compose"
    inv = inspect(stage)
    assert inv["generation"] == report["generation"] == 1
    assert inv["directory"] == report["directory"]
    assert inv["serial"] == report["serial"]
    assert inv["live"] == report["live"] == run("db", stage, "audit")["physical"]
    assert inv["records"] == report["records"] == report["live"] + report["rejected"]
    assert len(inv["entries"]) == report["segments"]
    assert report["bytes"] == (sum(e["file"]["bytes"] for e in inv["entries"])
                               + sum(r["log"]["bytes"] for r in inv["receipts"]))
    offset, keys, logs = 0, [], []
    for spec, part in zip(req["inputs"], report["inputs"], strict=True):
        s = inspect(spec["path"])
        assert part["directory"] == spec["directory"]
        assert part["generation"] == spec["generation"]
        raw = (work / spec["path"] / "CURRENT").read_bytes()
        assert part["checksum"] == int.from_bytes(raw[8:16], "little")
        assert part["offset"] == offset and part["records"] == s["records"]
        offset += part["records"]
        assert [p["source"] for p in part["segments"]] == [e["file"]["key"] for e in s["entries"]]
        keys.extend(p["target"] for p in part["segments"])
        assert [p["source"] for p in part["logs"]] == [
            r["log"]["key"] for r in s["receipts"] if r["rejected"]]
        logs.extend(p["target"] for p in part["logs"])
    assert offset == inv["records"]
    assert keys == [e["file"]["key"] for e in inv["entries"]]
    assert logs == [r["log"]["key"] for r in inv["receipts"] if r["rejected"]]
    return identity(report)


def publish(target, key):
    assert run("publish", target, data=key) == key
    assert not (work / (target + ".compose")).exists()
    assert inspect(target)["directory"] == key["directory"]


def compare(left, right):
    a, b = inspect(left), inspect(right)
    for x, y in zip(a["entries"], b["entries"], strict=True):
        assert artifact(left, a, x["file"]).read_bytes() == artifact(right, b, y["file"]).read_bytes()
        for field in ("base", "end", "rows", "deleted"):
            assert x[field] == y[field]
    for x, y in zip(a["receipts"], b["receipts"], strict=True):
        f, g = x.pop("log"), y.pop("log")
        assert x == y and f["bytes"] == g["bytes"]
        if x["rejected"]:
            body = artifact(left, a, f).read_bytes()[16:-8]
            assert body == artifact(right, b, g).read_bytes()[16:-8]


def refuse(req, error):
    run("compose", "refused", data=req, error=error)
    assert not (work / "refused").exists() and not (work / "refused.compose").exists()


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    for name in ("a", "b", "c", "empty", "serial", "duplicate", "unused"):
        run("init", name)
    # The log spans several segments. Its first and last ordinals gain a digit.
    streams = [("a", "first", point, 1),
               ("b", "second", point * 8 + bad + point * 89 + bad, 17),
               ("b", "third", point + bad, 2),
               ("c", "fourth", bad * 3, 2),
               ("empty", "fifth", b"", 1)]
    for name, token, data, batch in streams:
        add(name, token, data, batch)
        add("serial", token, data, batch)
    add("duplicate", "first", point, 1)
    refuse(request("a"), b"compose_inputs")
    refuse(request("a", "a"), b"compose_duplicate")
    refuse(request("a", "duplicate"), b"compose_token")
    refuse(request("a", "unused"), b"compose_empty")
    req = request("a", "b", "c", "empty")
    old = request("a", "b")
    old["inputs"][1]["generation"] -= 1
    refuse(old, b"compose_generation")
    cfg = dict(numeric=dict(paths=[["n"]]))
    (work / "config").write_text(json.dumps(cfg))
    run("init", "configured", "config")
    add("configured", "sixth", point)
    refuse(request("a", "configured"), b"compose_declaration")
    refuse(request("a", "b", config=cfg), b"compose_declaration")
    (work / "alias").symlink_to(work / "a")
    run("compose", "alias/sub", data=req, error=b"compose_path")
    (work / "link").symlink_to(work / "missing")
    run("compose", "link", data=req, error=b"directory_exists")

    key = prepare("combined", req)
    compare("serial", "combined.compose")
    run("compose", "combined", data=req, error=b"compose_stage")
    run("publish", "combined", data=dict(key, checksum=0), error=b"compose_identity")
    assert not (work / "combined").exists()
    reverse = prepare("reverse", request("c", "b", "a"))
    publish("reverse", reverse)
    run("publish", "reverse", data=key, error=b"compose_identity")
    assert run("db", "reverse", "query", data=dict(path=["n"], eq=4))["matches"][0]["ordinal"] == 4
    repeated = prepare("repeated", req)
    compare("combined.compose", "repeated.compose")
    (work / "repeated.compose" / "unexpected").touch()
    run("publish", "repeated", data=repeated, error=b"compose_files")

    # One segment can contain rows from several adds. Advance both
    # receipt cursors before reaching the last stored row.
    run("db", "b", "merge")
    merged = prepare("merged", request("a", "b", "c", "empty"))
    publish("merged", merged)
    run("compose", "stale", data=req, error=b"compose_generation")
    (work / "b" / "ADD").touch()
    refuse(request("a", "b"), b"add_active")
    (work / "b" / "ADD").unlink()
    b = inspect("b")
    assert len(b["entries"]) == 1
    before_damage = request("a", "b")
    for name, file, pos, error in (
        ("section", b["entries"][0]["file"], 232, b"section_checksum"),
        ("rejections", b["receipts"][0]["log"], 24, b"receipt_checksum"),
    ):
        path = artifact("b", b, file)
        saved = path.read_bytes()
        path.write_bytes(saved[:pos] + bytes([saved[pos] ^ 1]) + saved[pos + 1:])
        run("compose", name, data=before_damage, error=error)
        assert not (work / name).exists()
        assert not (work / (name + ".compose") / "CURRENT").exists()
        path.write_bytes(saved)
        run("compose", name, data=before_damage, error=b"compose_stage")
        run("publish", name, data=key, error=b"compose_inventory")
    for name in ("a", "b", "c", "empty"):
        (work / name).rename(work / (name + ".hidden"))
    publish("combined", key)
    publish("combined", key)
    run("compose", "combined", data=req, error=b"directory_exists")
    assert run("db", "combined", "gc")["unreferenced"] == []
    root = work / "combined" / "CURRENT"
    before = root.read_bytes()
    for (_, token, data, batch), r in zip(streams, inspect("combined")["receipts"], strict=True):
        assert add("combined", token, data, batch) == r
    assert root.read_bytes() == before
    q = dict(path=["n"], eq=4, limit=200, features=True)
    hits = run("db", "combined", "query", data=q)["matches"]
    assert [m["ordinal"] for m in hits] == [i for i in range(1, 102) if i not in (10, 100)]
    assert all(m["feature"] == json.loads(point[1:]) for m in hits)
    other = run("db", "merged", "query", data=q)["matches"]
    assert [m["ordinal"] for m in other] == [m["ordinal"] for m in hits]
    assert add("combined", "extra", point)["base"] == 105
    run("publish", "combined", data=key, error=b"compose_identity")

    # A merge can remove a mask without restoring the deleted row.
    run("db", "reverse", "delete", data=[4])
    refuse(request("reverse", "duplicate"), b"compose_deletions")
    run("db", "reverse", "merge")
    refuse(request("reverse", "duplicate"), b"compose_deletions")
    chain = dict(type="LineString", coordinates=[[i, i % 2] for i in range(34)])
    row = dict(type="Feature", properties=dict(n=4), geometry=chain)
    line = b'\x1e' + json.dumps(row).encode() + b'\n'
    # Exercise each header size and the declarations that share one.
    text = dict(analyzer="unicode18-v1", policy="osa-v1", paths=[["name"]])
    group = dict(path=["tags"], children=[dict(name="rank", kind="number")])
    for version, config in enumerate([
        dict(text=text), dict(distance=dict(radius_metres=6371000)),
        cfg, dict(text=text, groups=[group]),
    ], 2):
        (work / "config").write_text(json.dumps(config))
        names = [f"v{version}-{i}" for i in range(3)]
        for name in names:
            run("init", name, "config")
        for i in range(2):
            token = f"v{version}-input-{i}"
            for name in (names[i], names[2]):
                add(name, token, point + line + bad)
        target = f"v{version}"
        publish(target, prepare(target, request(*names[:2], config=config)))
        compare(names[2], target)
    print("composition checks passed")

"""Run with python3 tests/lexical.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
config = dict(analyzer="unicode18-v1", policy="osa-v1",
              paths=[["label"], ["names", "a.b"], ["name"]])


def call(*args, request=None, error=None):
    raw = request if isinstance(request, bytes) else json.dumps(request).encode()
    p = subprocess.run([exe, *map(str, args)], input=raw, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, request, p)
        assert json.loads(p.stderr)["error"] == error, (args, request, p.stderr)
    else:
        assert p.returncode == 0, (args, request, p.stderr)
        return json.loads(p.stdout)


def db(cmd, *args, **kw):
    return call("db", directory, cmd, *args, **kw)


def record(label, x=0, **other):
    feature = dict(type="Feature", properties=dict(label=label, **other),
                   geometry=dict(type="Point", coordinates=[x, 0]))
    return b"\x1e" + json.dumps(feature).encode() + b"\n"


def text(query, **kw):
    spec = dict(path=["label"], analyzer=config["analyzer"], query=query,
                edits=config["policy"], max_candidates=100, max_expansions=100)
    spec.update(kw)
    return dict(text=spec)


def check(request, expected, candidates=None, expansions=None):
    result = db("verify", request=request)
    actual = [m["ordinal"] for m in result["matches"]]
    assert actual == expected[:request.get("limit", 100)], (request, result, expected)
    assert result["total"] == result["text"]["verified"] == len(expected)
    if candidates is not None:
        assert result["text"]["candidates"] == candidates, result
    if expansions is not None:
        assert result["text"]["expansions"] == expansions, result
    return result


def artifact():
    inv = db("inspect")
    entry, = inv["entries"]
    return directory / f"sphere.{inv['directory']}.{entry['file']['key']}"


def load(name, records, batch):
    global directory
    directory = tmp / name
    src = tmp / "records"
    src.write_bytes(b"".join(records))
    assert call("init", directory, declaration)["text"] == config
    receipt = db("add", src, "once", batch)
    assert db("add", src, "once", batch) == receipt
    db("audit")
    return receipt["rejected"]


with tempfile.TemporaryDirectory() as work:
    tmp = Path(work)
    declaration = tmp / "config.json"
    directory = tmp / "plain"
    call("init", directory)
    db("query", request=text("a"), error="text_unconfigured")
    for change, error in [(dict(paths=[]), "text_paths"),
                          (dict(paths=[[]]), "text_path"),
                          (dict(paths=[["a"], ["a"]]), "text_path"),
                          (dict(policy="different"), "text_policy"),
                          (dict(analyzer="other"), "analyzer"),
                          (dict(extra=1), "text_config")]:
        declaration.write_text(json.dumps(dict(config, **change)))
        call("init", tmp / "bad", declaration, error=error)
        assert not (tmp / "bad").exists()
    declaration.write_text(json.dumps(config))

    directory = tmp / "empty"
    call("init", directory, declaration)
    check(text("empty"), [], 0, 0)
    assert db("join", request=dict(relation="intersects", left=text("empty")))["total"] == 0

    rows = [record(["Interstate 90", ["Memorial Highway", "Interstate 90"]]),
            record("Highway, 42: INTERSTATE", 1),
            record("Riverside Park", kind="green"),
            record(["PARK", None, 8, False], 5, kind="green"),
            record("Parks", 1),
            record("", names=[{"a.b": ["Second", ["First Place"]]}]),
            record("..."), record("caf\u00e9"), record("cafe\u0301"),
            record("\u6d3e\u6069\u91cc\u5947"), record("abcxxxx"), record("XY"),
            record("Waz\u00edbl\u00f3", name="Pine Ridge"),
            record("\u03c2"), record("Stra\u00dfe"), record("z"*255),
            record(["ghost", "z"*256], kind="ghost"),
            record("\u023a"*86), record("\u212a"*86),
            record("bad").replace(b'"bad"', b'"\\ud800"'),
            record("bad").replace(b'"bad"', b'"\xff"'),
            record("Park", kind="other")]
    assert load("split", rows, 3) == 5
    for step in ("split", "merged"):
        if step == "merged":
            db("merge")
            db("audit")
        check(text("interstate highway", edits="exact"), [2], 2)
        check(text("interstate highway", max_candidates=2), [2], 2)
        db("query", request=text("interstate highway", max_candidates=1), error="text_candidates")
        nearby = dict(text("interstate highway", max_candidates=1), center=[0, 0], radians=0.001)
        assert check(nearby, [], 1)["text"]["geometry_decodes"] >= 1
        check(dict(text("park", max_candidates=2), path=["kind"], eq="green"), [3, 4])
        check(dict(text("park park"), limit=0), [3, 4, 5, 22], 4, 2)
        check(text("park parks", max_expansions=2), [3, 4, 5, 22], 4, 2)
        check(text("riversdie park"), [3])
        check(text("riversdie park", edits="exact"), [])
        check(text("rivers", edits="exact"), [])
        check(text("caxxxx"), [])
        check(text("YX"), [])
        scans = len(db("inspect")["entries"])
        assert check(text("Xy " * 32, max_scans=scans), [12])["text"]["scans"] == scans
        check(text("FIRST place", path=["names", "a.b"]), [6])
        check(text("first second", path=["names", "a.b"]), [], 1)
        check(text("CAF\u00c9", edits="exact"), [8])
        check(text("cafe", edits="exact"), [9])
        check(text("\u6d3e\u6069\u91cc\u5947"), [10])
        check(text("\u6d3e\u6069", edits="exact"), [])
        check(text("Waziblo"), [13])
        check(text("waziblo", edits="exact"), [])
        check(text("\u03a3", edits="exact"), [14])
        check(text("strasse", edits="exact"), [])
        check(text("z"*255), [16])
        check(text("ghost"), [], 0, 0)
        check(dict(text("park"), path=["kind"], eq="ghost"), [])
        check(text("pine ridge", path=["name"]), [13])
        check(text("pine ridge"), [])
        for bad, error in [(text(""), "query_tokens"), (text("---"), "query_tokens"),
                           (text("x " * 33), "query_tokens"), (text("x"*256), "token_size"),
                           (text("\u023a"*86), "token_size"), (text("\u212a"*86), "token_size"),
                           (text("x", path=["missing"]), "text_path"),
                           (text("x", analyzer="other"), "analyzer"),
                           (text("x", edits="other"), "text_policy"),
                           (text("x", prefix=1), "text_request"),
                           (text("x", max_candidates=0), "text_bound"),
                           (text("park", max_expansions=1), "text_expansions"),
                           (text("park", max_postings=1), "text_postings"),
                           (text("park", max_scans=1), "text_scans"),
                           (dict(text("park", max_candidates=3), limit=0), "text_candidates")]:
            db("query", request=bad, error=error)
        for drive in ("left", "right"):
            join = dict(relation="intersects", left=text("park"), drive=drive)
            for right in [text("Riversdie"), dict(path=["kind"], eq="other")]:
                result = db("join", request=dict(join, right=right))
                assert result["total"] == 1 and result["left_text"]["verified"] == 4
            green = dict(text("park"), path=["kind"], eq="green")
            other = dict(text("park"), path=["kind"], eq="other")
            both = db("join", request=dict(join, left=green, right=other))
            assert both["total"] == 1 and both["left_text"]["verified"] == 2
            assert both["right_text"]["verified"] == 1
            result = db("join", request=join)
            assert result["total"] == 1 and "right_text" not in result
            assert db("join", request=dict(join, right=text("park")))["total"] == 2
            for a, b in [(text("park", max_candidates=3), text("absent")),
                        (text("absent"), text("park", max_candidates=3))]:
                db("join", request=dict(join, left=a, right=b), error="text_candidates")
    merged = artifact().read_bytes()
    assert load("rebuilt", rows, 100) == 5
    assert merged == artifact().read_bytes()
    directory = tmp / "split"
    db("delete", request=[5, 22])
    for step in ("masked", "compacted"):
        if step == "compacted":
            db("merge")
        db("audit")
        check(text("park", max_expansions=1, max_candidates=2), [3, 4], 2, 1)
        db("query", request=text("park", max_candidates=1), error="text_candidates")
    compacted = artifact().read_bytes()
    rows[4] = rows[21] = b"\x1e{}\n"
    assert load("fresh", rows, 100) == 7
    assert compacted == artifact().read_bytes()

    # Changing the embedded declaration cannot reinterpret the stored keys.
    path = artifact()
    data = path.read_bytes()
    assert b'unicode18-v1' in data
    path.write_bytes(data.replace(b'unicode18-v1', b'unicode18-v2'))
    db("inspect", error="segment_config")

    # In the split layout the second row exceeds the candidate limit
    # before the second distinct expansion turns up in the last segment.
    assert load("precedence", [record(s) for s in ("park", "park", "parks")], 1) == 0
    for step in ("split", "merged"):
        if step == "merged":
            db("merge")
        db("query", request=text("park", max_expansions=1, max_candidates=1),
           error="text_expansions")
        db("query", request=text("park", max_expansions=2, max_candidates=1),
           error="text_candidates")

    assert load("shared", [record(s) for s in ("park", "park", "parks")], 1) == 0
    db("delete", request=[1])
    check(text("park", edits="exact", max_expansions=1), [2], 1, 1)
    db("merge")
    check(text("park", edits="exact", max_expansions=1), [2], 1, 1)

    # The lexical data follows the first twelve padded sections. Damage
    # a key while leaving its record and posting bounds in the file.
    path = artifact()
    data = path.read_bytes()
    lengths = struct.unpack_from("<12Q", data, 64)
    start = 280 + sum((n + 7) // 8 * 8 for n in lengths)
    assert data[start+12:start+16] == b"park"
    path.write_bytes(data[:start] + struct.pack("<Q", 4) + data[start+8:])
    db("query", request=text("park"), error="text_key")
    path.write_bytes(data[:start+12] + b"\xff" + data[start+13:])
    db("query", request=text("park"), error="term_utf8")
    db("audit", error="section_checksum")

    # Every flag bit is required. The last row matches all the postings
    # but supplies its words in different strings.
    words = [f"word{i}" for i in range(32)]
    full = " ".join(words)
    rows = [record(full), record(" ".join(words[:-1])), record(words)]
    assert load("width", rows, 2) == 0
    check(text(full, edits="exact"), [1], 2, 32)
    db("query", request=text(full + " extra"), error="query_tokens")

    # U+023A folds to a three-byte letter. U+212A folds to ASCII.
    rows = [record("\u023a"*85), record("\u212a"*85), record("\U00010400"),
            record("same", name="other"), record("other", name="same")]
    assert load("unicode", rows, 2) == 0
    check(text("\u2c65"*85, edits="exact"), [1])
    check(text("k"*85, edits="exact"), [2])
    check(text("\U00010428", edits="exact"), [3])
    check(text("same"), [4])
    check(text("same", path=["name"]), [5])

    # A merge must check the source term data before publishing.
    inv = db("inspect")
    file = inv["entries"][0]["file"]
    path = directory / f"sphere.{inv['directory']}.{file['key']}"
    data = bytearray(path.read_bytes())
    lengths = struct.unpack_from("<13Q", data, 64)
    start = 280 + sum((n + 7) // 8 * 8 for n in lengths[:12])
    data[start + 12] ^= 1
    path.write_bytes(data)
    db("merge", error="section_checksum")
    assert db("inspect") == inv

    print("lexical membership, bounds, joins and native rebuild checks passed")

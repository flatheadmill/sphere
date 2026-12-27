"""Run with PATH_TO_SPHERE and Riffle tests/fixtures/school-tags.jsonl.

The South Dakota OSM properties supply the sibling pairs. Coordinates below
are synthetic controls, not embeddings. No source data is bundled here.
"""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def unpack(data, fmt="Q"):
    return [item[0] for item in struct.iter_unpack("<" + fmt, data)]


def decode(file):
    raw = file.read_bytes()
    assert raw[:8] == b"SPHERE16"
    pos = 64 + 17 * 16 + 8
    sections = []
    for size in unpack(raw[64:64 + 17 * 8]):
        sections.append(raw[pos:pos + size])
        pos += (size + 7) & ~7
    assert pos == len(raw)
    ids = unpack(sections[0])
    starts = unpack(sections[14][16:16 + 4 * (len(ids) + 1)], "I")
    manifest, arena = sections[15:]
    assert manifest[:8] == b"SPHCOL01"
    assert unpack(manifest[96:112]) == [3, 5]
    slots = []
    for i in range(5):
        entry = unpack(manifest[128 + 112*i:128 + 112*(i+1)])
        field, domain, rows, kind = entry[:4]
        assert (field, domain, rows, kind) == (
            i, int(i >= 3), starts[-1] if i >= 3 else len(ids), [1, 2, 3, 1, 1][i])
        p, size, o, length, v, width = entry[7:13]
        flags = arena[p:p+size]
        offsets = unpack(arena[o:o+length])
        values = arena[v:v+width]
        column = []
        for j, flag in enumerate(flags):
            if not flag:
                column.append(None)
            elif kind == 3:
                column.append(list(struct.unpack_from("<ff", values, j*8)))
            else:
                data = values[offsets[j]:offsets[j+1]]
                if kind == 1:
                    column.append(data.decode())
                else:
                    # Source ordinals are positive integers. Decode their
                    # decimal exponent and significant digits independently.
                    assert data[0] == 2 and data[-1] == 0
                    exponent = int.from_bytes(data[1:9], "big") - (1 << 63)
                    digits = data[9:-1]
                    assert exponent >= len(digits)
                    column.append(int(digits) * 10 ** (exponent - len(digits)))
        slots.append(column)
    for i, ordinal in enumerate(ids):
        yield ordinal, (slots[0][i], slots[1][i], slots[2][i],
                        [(slots[3][j], slots[4][j]) for j in range(starts[i], starts[i+1])])


def main():
    exe, source = map(Path, sys.argv[1:])
    exe = exe.resolve()
    expected = {}
    with tempfile.TemporaryDirectory() as tmp:
        def run(*args, req=None):
            p = subprocess.run([exe, *args], cwd=tmp, input=json.dumps(req).encode(),
                               capture_output=True, timeout=30)
            assert p.returncode == 0, (args, p.stderr)
            return json.loads(p.stdout)

        def db(*args, **kw):
            return run("db", "places", *args, **kw)

        roots = [dict(path=["name"], kind="string"), dict(path=["number"], kind="number"),
                 dict(path=["v"], kind="vector", dimension=2)]
        group = dict(path=["tags"], children=[dict(name=k, kind="string") for k in ("key", "value")])
        config = dict(columns=dict(budget=67108864, roots=roots),
                      numeric=dict(paths=[["number"]]), groups=[group])
        Path(tmp, "settings").write_text(json.dumps(config))
        run("init", "places", "settings")
        with Path(tmp, "input").open("wb") as out:
            for n, line in enumerate(source.read_text().splitlines(), 1):
                feature = json.loads(line)
                props = feature["properties"]
                pairs = list(props.items())
                number = feature["source"]["ordinal"]
                vector = [n, -n] if n % 3 else None
                expected[n] = (props.get("name"), number, vector, pairs)
                fields = dict(number=number, tags=[dict(key=k, value=v) for k, v in pairs])
                if "name" in props:
                    fields["name"] = props["name"]
                if vector:
                    fields["v"] = vector
                feature["properties"] = fields
                out.write(b"\x1e" + json.dumps(feature).encode() + b"\n")
        assert len(expected) == 8
        assert db("add", "input", "source", "2")["rejected"] == 0
        for phase in ("loaded", "deleted", "merged"):
            if phase == "deleted":
                db("delete", req=[2, 5])
            if phase == "merged":
                db("merge")
                db("gc", "apply")
            inv = db("inspect")
            ledger = []
            for e in inv["entries"]:
                path = Path(tmp, "places", f"sphere.{inv['directory']}.{e['file']['key']}")
                ledger.extend(decode(path))
            live = [n for n in expected if phase == "loaded" or n not in (2, 5)]
            physical = live if phase == "merged" else list(expected)
            assert ledger == [(n, expected[n]) for n in physical]
            assert db("audit")["live"] == len(live)
            leaves = [dict(child="key", eq="amenity"), dict(child="value", eq="school")]
            for same in (True, False):
                scopes = [leaves] if same else [[leaf] for leaf in leaves]
                query = dict(exists=[dict(path=["tags"], all=s) for s in scopes])
                want = []
                for n in live:
                    pairs = expected[n][3]
                    if (("amenity", "school") in pairs if same else
                            any(k == "amenity" for k, _ in pairs) and any(v == "school" for _, v in pairs)):
                        want.append(n)
                for cmd in ("query", "verify"):
                    assert [m["ordinal"] for m in db(cmd, req=query)["matches"]] == want
                print(phase, "same" if same else "separate", want)
            print(phase, len(ledger), "physical roots", sum(len(v[3]) for _, v in ledger), "child rows")


if __name__ == "__main__":
    main()

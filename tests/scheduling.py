"""Run with python3 tests/scheduling.py PATH_TO_SPHERE."""
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


exe = Path(sys.argv[1]).resolve()


def call(*args, request=None, error=None, threads=None):
    env = os.environ.copy()
    if threads:
        env["BLOOD_THREADS"] = str(threads)
    p = subprocess.run([exe, *map(str, args)], input=json.dumps(request).encode(),
                       capture_output=True, timeout=30, env=env)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, p)
        assert json.loads(p.stderr)["error"] == error, (args, p.stderr)
        return
    assert p.returncode == 0, (args, p.stderr)
    return [json.loads(line) for line in p.stdout.splitlines()]


def db(*args, **kw):
    return call("db", directory, *args, **kw)


def counts(obj):
    if isinstance(obj, list):
        return [counts(v) for v in obj]
    if isinstance(obj, dict):
        return {k: counts(v) for k, v in obj.items() if k != "ns" and not k.endswith("_ns")}
    return obj


def compare(cmd, requests):
    expected = counts(db(cmd, request=requests))
    for width in [1, 2, 4, 16, 1000000]:
        actual = db(cmd, "workers", width, request=requests)
        assert counts(actual) == expected, (cmd, width)
    assert counts(db(cmd, "workers", 8, request=requests, threads=1)) == expected
    return expected


def point(x):
    return dict(type="Point", coordinates=[x, 0])


def line(*points):
    return dict(type="LineString", coordinates=points)


def square(x, y, r):
    ring = [[x-r, y-r], [x+r, y-r], [x+r, y+r], [x-r, y+r], [x-r, y-r]]
    return dict(type="MultiPolygon", coordinates=[[ring]])


def populate():
    # Repeat this mix in every segment. A point-only test would leave
    # most of the edge and containment counters at zero.
    shapes = [
        line([-1, 0], [3, 0]), line([0.5, 0.2], [2, 0.2]),
        line([-1, 1], [0.5, 2]), line([5.25, 0], [6, 0.5]),
        line([-2, -2], [1, 2]), line([-4, 4], [3, -1]),
        square(1, 0, 0.5), square(2, 2, 1), square(6, 1, 0.8),
        line(*[[j / 8, 0.25 if j % 2 else 0.5] for j in range(33)]),
    ]
    with source.open("w") as f:
        for i in range(4096):
            properties = dict(a=i % 7, state=str(i % 3), name="River Park",
                              tags=[dict(kind=str(i % 2))])
            if i % 512 == 41:
                properties["rare"] = True
            k = i % 512 - 20
            geometry = shapes[k] if 0 <= k < len(shapes) else point(i % 31)
            item = dict(type="Feature", geometry=geometry, id=i, properties=properties)
            print(chr(30) + json.dumps(item), file=f)
    assert db("add", source, "data", 512)[0]["rejected"] == 0


def geometry_byte(inv, segment, row, offset):
    # The geometry offsets and data are the second and fourth sections.
    key = inv["entries"][segment]["file"]["key"]
    file = directory / f"sphere.{inv['directory']}.{key}"
    data = file.read_bytes()
    lengths = struct.unpack_from("<15Q", data, 64)
    offsets = 64 + 15 * 16 + 8 + lengths[0]
    base = offsets + sum((n + 7) // 8 * 8 for n in lengths[1:3])
    start = struct.unpack_from("<Q", data, offsets + row * 8)[0]
    file.write_bytes(data[:base + start + offset] + b"\xff" + data[base + start + offset + 1:])
    return file, data


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    directory = root / "directory"
    source = root / "input"
    config = root / "config"
    tag = dict(path=["tags"], children=[dict(name="kind", kind="string")])
    config.write_text(json.dumps(dict(groups=[tag], numeric=dict(paths=[["a"]]),
                                      text=dict(paths=[["name"]], analyzer="unicode18-v1",
                                                policy="osa-v1"))))
    call("init", directory, config)
    cap = dict(center=[0, 0], radians=math.pi)
    exact = dict(path=["state"], eq="1")
    near = dict(within=dict(geometry=point(1), distance=dict(unit="deg", value=4)))
    combined = dict(exact=[exact], ranges=[dict(path=["a"], gte=1)],
                    exists=[dict(path=["tags"], all=[dict(child="kind", eq="1")])])
    text = dict(path=["name"], query="river park", edits="osa-v1", analyzer="unicode18-v1",
                max_expansions=2, max_candidates=5000)
    requests = [dict(cap, limit=0), dict(cap, limit=541, features=True),
                dict(cap, **exact, limit=8000), dict(cap, **combined),
                dict(near, **combined, features=True), dict(near, limit=10000),
                dict(intersects=point(7)), dict(range=dict(path=["a"], gt=3)),
                dict(near, text=text), exact, combined]
    sparse = dict(path=["rare"], eq=True)
    crossing = line([1, -1], [1, 1])
    # The point at (10, 0) lies in the box but outside the root
    # ball. The short vertical line only meets the second run of
    # the long line.
    diamond = line([10.1, 0.9], [9.1, 1.9], [8.1, 0.9], [9.1, -0.1])
    requests.extend([dict(intersects=diamond, **sparse),
                     dict(intersects=line([3.8, 0.1], [3.8, 0.55])),
                     dict(near, **sparse), dict(intersects=point(10), **sparse),
                     dict(intersects=crossing), dict(intersects=square(2, 0.5, 0.2)),
                     dict(intersects=line([1, 0.15], [2, 0.25]))])
    for geometry, value in [(point(1), 0), (point(1), 0.2), (crossing, 0.1),
                            (line([1, 0.15], [2, 0.25]), 0.01)]:
        requests.append(dict(within=dict(geometry=geometry, distance=dict(unit="deg", value=value))))
    compare("query", requests)
    for bad in ["0", "-1", "x", "18446744073709551616"]:
        db("query", "workers", bad, request=cap, error="positive_integer")
    db("join", "workers", 2, error="usage")
    db("query", "workers", error="usage")
    populate()
    db("delete", request=[1, 13, 512, 1029, 3081])
    for cmd in ["query", "verify"]:
        results = compare(cmd, requests)
        for group in ["within", "intersects"]:
            seen = {k: sum(r.get(group, {}).get(k, 0) for r in results)
                    for item in results for k in item.get(group, {})}
            assert seen and all(seen.values()), (group, seen)
        assert results[3]["exact"][0]["postings"] > 0
        assert results[3]["ranges"][0]["live_rows"] > 0
        assert results[3]["exists"][0]["parents"] > 0
        assert results[0]["total"] == 4091 and not results[0]["matches"]
        assert len(results[1]["matches"]) == 541
        assert results[1]["matches"][-1]["ordinal"] == 544
        db(cmd, "workers", 8, request=dict(text=dict(text, max_candidates=2)),
           error="text_candidates")

    # An error at the end of the earlier segment takes precedence over
    # one found immediately in a later segment, even with a zero limit.
    inv = db("inspect")[0]
    earlier = geometry_byte(inv, 1, 511, 0)
    later = geometry_byte(inv, 3, 0, 1)
    equator = line([0, 0], [17, 0])
    zero = dict(geometry=equator, distance=dict(unit="deg", value=0))
    for width in [1, 2, 4, 8]:
        for cmd in ["query", "verify"]:
            db(cmd, "workers", width, request=dict(cap, limit=0), error="geometry_shape")
            db(cmd, "workers", width, request=dict(cap, radians=1, exact=[dict(path=["state"], eq="0")]),
               error="geometry_shape")
            db(cmd, "workers", width, request=dict(intersects=equator), error="geometry_shape")
            db(cmd, "workers", width, request=dict(within=zero), error="geometry_shape")
    earlier[0].write_bytes(earlier[1])
    db("query", "workers", 4, request=cap, error="geometry_size")
    # This earlier row does not meet the property condition. A cap
    # verifies its segment immediately. A selector finishes selection
    # everywhere before it checks the first segment.
    skipped = geometry_byte(inv, 1, 510, 0)
    term = dict(path=["state"], eq="0")
    for width in [1, 2, 4, 8]:
        db("verify", "workers", width, request=dict(cap, **term), error="geometry_shape")
        db("verify", "workers", width, request=dict(cap, radians=1, exact=[term]),
           error="geometry_size")
    skipped[0].write_bytes(skipped[1])
    later[0].write_bytes(later[1])
    db("merge")
    compare("verify", requests)
    # Property lookups need more rows before the reader uses two
    # workers. Give the reader four more segments of 4096 rows.
    for batch in ["second", "third", "fourth", "fifth"]:
        assert db("add", source, batch, 4096)[0]["rejected"] == 0
    properties = [exact, dict(range=dict(path=["a"], gt=3)), combined]
    compare("query", properties)
    print("directory order, limits, masks, counters and first errors passed")

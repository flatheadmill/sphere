"""Run with python3 tests/segment.py PATH_TO_SPHERE."""
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()


def run(*args, request=None, ok=True):
    result = subprocess.run(
        [exe, *args], input=json.dumps(request).encode(), capture_output=True
    )
    assert result.returncode == (0 if ok else 2), (args, result.stderr[:300])
    return result


def feature(kind, coords, **props):
    return dict(type="Feature", id=len(features) + 1, properties=props,
                source=dict(test=True), geometry=dict(type=kind, coordinates=coords))


def cap(x, y, radius=1e-20, **extra):
    return dict(center=[x, y], radians=radius, limit=1000, **extra)


features = []
features.append(feature("Point", [0, 0], value="3308"))
features.append(feature("Point", [0, 0], value=3308))
features.append(feature("Point", [0, 0], value=True))
features.append(feature("LineString", [[179, 0], [-179, 0]]))
features.append(feature("MultiPolygon", [
    [[[0, 0], [8, 0], [8, 8], [0, 8], [0, 0]],
     [[1, 1], [1, 6], [6, 6], [6, 1], [1, 1]]],
    [[[2, 2], [3, 2], [3, 3], [2, 3], [2, 2]]]
]))
features.append(feature("Point", [2.123456789, 90]))
features.append(feature("Point", [1, -90]))
features.append(feature("LineString", [[-1, 45], [1, 45]]))
features.append(feature("Point", [0, 0], **{"a.b": 1, "a": {"b": 2}}))
features.append(feature("Point", [0, 0], value=[True, True, 9007199254740993]))

expected = [
    (cap(0, 0, path=["value"], eq="3308"), [1]),
    (cap(0, 0, path=["value"], eq=3308.0), [2]),
    (cap(0, 0, path=["value"], eq=True), [3, 10]),
    (cap(0, 0, path=["value"], eq=9007199254740993), [10]),
    (cap(0, 0, path=["value"], eq=9007199254740992), []),
    (cap(0, 0, path=["a.b"], eq=1), [9]),
    (cap(0, 0, path=["a", "b"], eq=1), []),
    (cap(0, 0, path=["source", "test"], eq=True), []),
    (cap(180, 0), [4]), (cap(7, 7), [5]), (cap(4, 4), []),
    (cap(2.5, 2.5), [5]), (cap(4, 0), [5]), (cap(0, 90), [6]),
    (cap(0, 45), []),
    (cap(0, math.degrees(math.atan(1 / math.cos(math.radians(1)))), 1e-11), [8]),
]

rng = random.Random(32)
centers = [[lon, lat] for lon in range(-180, 181, 15)
           for lat in [-89, -45, -1, 44, 89]]
for lon, lat in centers:
    features.append(feature("Point", [lon, lat]))
    features.append(feature("LineString", [[lon, lat], [lon, lat + 0.2]]))

cases = [cap(x, y) for x, y in centers]
for _ in range(200):
    cases.append(cap(rng.uniform(-180, 180), rng.uniform(-90, 90),
                     10 ** rng.uniform(-13, 0.49)))
cases += [cap(35, 23, r) for r in (math.pi / 2, math.pi - 1e-12, math.pi)]


def exercise(folder):
    source = folder / "features"
    segment = folder / "index"
    records = [b'\x1e' + json.dumps(f).encode() + b'\n' for f in features]
    records.insert(10, b'\x1e{"incomplete":\n')
    source.write_bytes(b''.join(records))
    reference = None
    for codec in ["plain", "e7", "xyz"]:
        for scheme in ["anchor", "ancestor"]:
            result = run("ingest", source, segment, codec, scheme)
            assert json.loads(result.stderr) == dict(ordinal=11, reason="invalid_json")
            assert json.loads(result.stdout)["rejected"] == 1
            run("audit", segment)
            dump = run("dump", segment)
            assert [json.loads(x) for x in dump.stdout.split(b'\x1e')[1:]] == features
            requests = [q for q, _ in expected] + cases
            results = run("verify", segment, request=requests)
            answers = [json.loads(x)["ordinals"] for x in results.stdout.splitlines()]
            assert len(answers) == len(requests)
            for (_, want), got in zip(expected, answers):
                assert want == got, (codec, scheme, want, got)
            assert len(answers[-1]) == len(features)
            if reference is None:
                reference = answers
            assert reference == answers
            run("query", segment, request=cap(0, 0, 0), ok=False)
            run("query", segment, request=cap(0, 0, 4), ok=False)
            print(codec, scheme, len(answers), "queries")

    buf = segment.read_bytes()
    segment.write_bytes(buf[:-1])
    run("inspect", segment, ok=False)
    bad = bytearray(buf)
    offset = 200 + struct.unpack_from("<Q", buf, 64)[0] + 8
    struct.pack_into("<Q", bad, offset, 2**64 - 1)
    segment.write_bytes(bad)
    run("inspect", segment)
    run("dump", segment, ok=False)
    run("audit", segment, ok=False)


with tempfile.TemporaryDirectory() as directory:
    exercise(Path(directory))


def boundaries(folder):
    # The equator is exactly a right angle from a pole. An interior
    # foot on the equator is exactly a latitude away from the center.
    source = folder / "edges"
    segment = folder / "mapped"
    seam = math.degrees(math.atan(abs(math.sin(math.radians(-100)))))
    examples = [
        feature("Point", [0, 0]),
        feature("LineString", [[-25, 0], [25, 0]]),
        feature("Point", [0, -90]),
        feature("LineString", [[-100, seam - 0.01], [-100, seam + 0.01]]),
    ]
    source.write_bytes(b"".join(b"\x1e" + json.dumps(f).encode() + b"\n" for f in examples))
    queries = []
    for radius in [math.pi / 2 - 1e-8, math.pi / 2, math.pi / 2 + 1e-8,
                   math.pi - 1e-10, math.pi]:
        answer = [4]
        if radius >= math.pi / 2:
            answer = [1, 2, 4]
        if radius == math.pi:
            answer = [1, 2, 3, 4]
        queries.append((cap(0, 90, radius), answer))
    queries.extend([
        (cap(4, math.degrees(1e-14), 0.99e-14), []),
        (cap(4, math.degrees(1e-14), 1.01e-14), [2]),
        (cap(-100, seam, 1e-10), [4]),
    ])
    for scheme in ("anchor", "ancestor"):
        run("ingest", source, segment, "e7", scheme)
        got = run("verify", segment, request=[q for q, _ in queries])
        assert [json.loads(x)["ordinals"] for x in got.stdout.splitlines()] == [
            expected_rows for _, expected_rows in queries
        ]


with tempfile.TemporaryDirectory() as directory:
    boundaries(Path(directory))

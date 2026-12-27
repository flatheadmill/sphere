"""Check packed edge runs against the source vertices and minor arcs."""
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def run(*args, data=None):
    p = subprocess.run([sys.argv[1], *args], input=json.dumps(data).encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert not p.returncode, (args, p.stderr[:400])
    return json.loads(p.stdout)


def ring(n, x):
    coords = [[x + math.cos(i * math.tau / n), math.sin(i * math.tau / n)]
              for i in range(n)]
    return coords + coords[:1]


def unit(p):
    norm = math.hypot(*p)
    return [v / norm for v in p]


def vector(coord):
    x, y = map(math.radians, coord)
    return [math.cos(x) * math.cos(y), math.sin(x) * math.cos(y), math.sin(y)]


def check_tree(data, chains):
    leaves = []
    for chain in chains:
        points = list(map(vector, chain))
        for i in range(0, len(points) - 1, 16):
            leaves.append(points[i:i + 17])
    n, = struct.unpack_from('<Q', data)
    assert n == len(leaves)
    assert len(data) == 8 + 32 * max(2 * n - 1, 0)
    records = iter(struct.iter_unpack('<4d', data[8:]))

    def descend(runs):
        x, y, z, r = next(records)
        c = (x, y, z)
        assert 0 <= r and r*r < 1 + x*x + y*y + z*z
        for points in runs:
            for a, b in zip(points, points[1:]):
                for k in range(5):
                    p = unit([(4 - k) * u + k * v for u, v in zip(a, b)])
                    assert math.dist(p, c) <= r
        if len(runs) > 1:
            mid = len(runs) // 2
            descend(runs[:mid])
            descend(runs[mid:])

    if leaves:
        descend(leaves)
    assert next(records, None) is None


def read_trees(db):
    inv = run("db", db, "inspect")
    trees = {}
    for entry in inv["entries"]:
        path = db / f"sphere.{inv['directory']}.{entry['file']['key']}"
        data = path.read_bytes()
        assert data[:8] == b"SPHERE11"
        sizes = struct.unpack_from("<10Q", data, 64)
        start = 232
        rows = entry["rows"]
        ids = struct.unpack_from(f"<{rows}Q", data, start)
        directory = start + sum((n + 7) // 8 * 8 for n in sizes[:8])
        offsets = struct.unpack_from(f"<{rows + 1}Q", data, directory)
        tree = directory + sizes[8]
        assert offsets[0] == 0 and offsets[-1] == sizes[9]
        for ordinal, a, b in zip(ids, offsets, offsets[1:]):
            trees[ordinal] = data[tree+a:tree+b]
    return trees


def feature(geometry):
    return b'\x1e' + json.dumps(dict(type="Feature", properties={},
                                  geometry=geometry)).encode() + b'\n'


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    db = folder / 'store'
    source = folder / 'features'
    rings = [ring(n, 4*i) for i, n in enumerate([3, 15, 16, 17, 32, 33])]
    line = [[43 + i * 0.1, i % 2] for i in range(34)]
    rows = [
        dict(type="Point", coordinates=[4, 0]),
        dict(type="MultiPolygon", coordinates=[[points] for points in rings]),
        dict(type="LineString", coordinates=line),
        dict(type="LineString", coordinates=line[::-1]),
    ]
    source.write_bytes(b''.join(map(feature, rows)))
    run("init", db)
    assert run("db", db, "add", source, "load", "2")["rejected"] == 0
    run("db", db, "audit")
    trees = read_trees(db)
    for i, chains in enumerate([[], rings, [line], [line[::-1]]], 1):
        check_tree(trees[i], chains)
    run("db", db, "delete", data=[1])
    run("db", db, "merge")
    run("db", db, "audit")
    del trees[1]
    assert trees == read_trees(db)
    print("edge runs, arc coverage and tree copies after deletion passed")


def line(coords):
    return dict(type="LineString", coordinates=coords)


def circle(n, x, scale):
    return [[x + u * scale, v * scale] for u, v in ring(n, 0)]


def check_pairs(db, cases):
    for i, (a, b, intersects) in enumerate(cases):
        x, y = 2*i + 1, 2*i + 2
        for drive in ("left", "right"):
            q = dict(left=dict(path=["key"], eq=x), right=dict(path=["key"], eq=y),
                     drive=drive, relation="intersects")
            for request in (q, dict(q, relation="within", distance=dict(value=0, unit="rad"))):
                answer = run("db", db, "join", data=request)
                found = [(p["left"]["ordinal"], p["right"]["ordinal"]) for p in answer["matches"]]
                assert found == ([(x, y)] if intersects else []), (i, request, found)
        for shape, expected in [(a, y), (b, x)]:
            answer = run("db", db, "verify", data=dict(intersects=shape, limit=1000))
            assert (expected in [p["ordinal"] for p in answer["matches"]]) == intersects


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    db = folder / "index"
    run("init", db)
    # Cross a cube face, once at a shared vertex and once inside an edge.
    east = [[29 + i, 0] for i in range(34)]
    cases = []
    for x in [45, 45.5, 61.5, 62, 62.5]:
        north = [[x, i - (16 if x in (45, 62) else 16.5)] for i in range(34)]
        for a in [east, east[::-1]]:
            cases.append((line(a), line(north), x <= 62))
    shell = circle(65, 0, 4)
    hole = circle(33, 0, 2)[::-1]
    island = circle(17, 0, 0.5)
    for k in (0, 15, 16, 32):
        rotated = shell[k:-1] + shell[:k+1]
        region = dict(type="MultiPolygon", coordinates=[[rotated, hole], [island]])
        cases += [(region, line([[0, 0], [0.1, 0.1]]), True),
                  (region, line([[1, 0], [1, 0.1]]), False),
                  (region, line([[3, 0], [3, 0.1]]), True),
                  (region, line([[-6, 1], [6, 1]]), True)]
    # The only contact lies on the last edge of a 17-edge ring.
    boundary = [[x, 0] for x in range(16)] + [[0, 5], [0, 0]]
    cases.append((dict(type="MultiPolygon", coordinates=[[boundary]]),
                  line([[-2, 2], [1, 2]]), True))
    source = folder / "features"
    with source.open("wb") as out:
        for i, shape in enumerate((s for a, b, _ in cases for s in (a, b)), 1):
            out.write(b'\x1e' + json.dumps(dict(type="Feature", geometry=shape,
                                               properties=dict(key=i))).encode() + b'\n')
    assert run("db", db, "add", source, "features", "17")["rejected"] == 0
    check_pairs(db, cases)
    run("db", db, "merge")
    run("db", db, "audit")
    check_pairs(db, cases)
    print("shared vertices, ring closures, islands and crossings passed")


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    db = folder / "proximity"
    run("init", db)
    shell = [[-5, -5], [5, -5], [5, 6], [-5, 6], [-5, -5]]
    hole = [[-i * 0.2, 0] for i in range(16)] + [[0, 4], [0, 0]]
    polygon = dict(type="MultiPolygon", coordinates=[[shell, hole]])
    equator = line([[i - 16, 0] for i in range(34)])
    meridian = line([[180, i - 16] for i in range(34)])
    pairs = [(polygon, [-0.1, 1]), (equator, [17.1, 0]),
             (equator, [0.5, 0.1]), (meridian, [-179.9, 0.5])]
    source = folder / "features"
    with source.open("wb") as out:
        for i, (shape, p) in enumerate(pairs):
            for side, g in enumerate((shape, dict(type="Point", coordinates=p))):
                row = dict(type="Feature", properties=dict(key=2*i+side), geometry=g)
                out.write(b'\x1e' + json.dumps(row).encode() + b'\n')
    assert run("db", db, "add", source, "features", "3")["rejected"] == 0
    for i in range(len(pairs)):
        for drive in ("left", "right"):
            for degrees, count in [(0.09, 0), (0.11, 1)]:
                q = dict(left=dict(path=["key"], eq=2*i), right=dict(path=["key"], eq=2*i+1),
                         drive=drive, relation="within", distance=dict(value=degrees, unit="deg"))
                response = run("db", db, "join", data=q)
                assert response["total"] == count, (i, q, response)
                if count and i != 1:
                    assert response["stats"]["interior_angles"] > 0
    print("positive distance across leaves, a closing edge and the date line passed")

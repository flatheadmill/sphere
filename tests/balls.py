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

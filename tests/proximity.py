"""Run with python3 tests/proximity.py PATH_TO_SPHERE."""
import itertools
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()


def call(*args, request=None, error=None):
    raw = request if isinstance(request, bytes) else json.dumps(request).encode()
    p = subprocess.run([exe, *map(str, args)], input=raw, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, request, p)
        assert json.loads(p.stderr)["error"] == error, (args, request, p.stderr)
    else:
        assert p.returncode == 0, (args, p.stderr)
        return [json.loads(line) for line in p.stdout.splitlines()]


def db(*args, **kw):
    return call("db", directory, *args, **kw)


def load(name, geometries, config=None, batch=5):
    global directory
    directory = root / name
    if config is None:
        call("init", directory)
    else:
        declaration.write_text(json.dumps(config))
        call("init", directory, declaration)
    with (root / "data").open("wb") as stream:
        for i, g in enumerate(geometries):
            f = dict(type="Feature", geometry=g, properties=dict(i=i, label="all"))
            stream.write(b"\x1e" + json.dumps(f).encode() + b"\n")
    receipt, = db("add", root / "data", "one", batch)
    assert receipt["rejected"] == geometries.count(None), receipt
    db("audit")


def point(x, y):
    return dict(type="Point", coordinates=[x, y])


def line(*points):
    return dict(type="LineString", coordinates=points)


def box(x, y, size):
    return [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]


def area(*rings):
    return dict(type="MultiPolygon", coordinates=[rings])


def selector(i):
    return dict(path=["i"], eq=i)


def within(value, unit="rad", **kw):
    return dict(relation="within", distance=dict(value=value, unit=unit), **kw)


def counts(requests, expected):
    results = db("join", request=requests)
    assert len(results) == len(expected)
    for q, result, n in zip(requests, results, expected):
        assert result["total"] == n, (q, result, n)


def segment():
    inv, = db("inspect")
    key = inv["entries"][0]["file"]["key"]
    return directory / f"sphere.{inv['directory']}.{key}"


# Degrees of separation along a meridian or the equator. The hole
# contains both the point and the short line. Its west side is nearest.
equator = line([-5, 0], [5, 0])
hole = area(box(-8, -8, 16), box(0, -2, 4)[::-1])
horizontal = line(*[[i - 8.5, 0] for i in range(17)])
vertical = line(*[[0, 16.25 - i] for i in range(17)])
cases = [
    (point(-180, 0), point(180, 0), 0),
    (point(12, 90), point(-55, 90), 0),
    (point(0, 0), point(90, 0), 90),
    (point(0, 0), point(180, 0), 180),
    (point(0, 0), point(179.99999999, 0), 179.99999999),
    (point(44, 0), point(46, 0), 2),
    (point(0, 90), equator, 90),
    (point(0, 89.9999999), equator, 89.9999999),
    (point(0, 1), equator, 1),
    (point(0, 0.00000000001), equator, 0.00000000001),
    (point(6, 0), equator, 1),
    (point(180, 0), line([0, 0], [-59, 0], [59, 0]), 121),
    (point(180, 1), line([179, 0], [-179, 0]), 1),
    (point(0, 90), line([0, 89], [180, 89]), 0),
    (point(1, 0), hole, 1),
    (point(-2, 0), hole, 0),
    (equator, line([0, -1], [0, 1]), 0),
    (equator, line([0, 1], [0, 2]), 1),
    (equator, line([180, -1], [180, 1]),
     math.degrees(math.acos(-math.cos(math.radians(5)) * math.cos(math.radians(1))))),
    (line([1, 0], [2, 0]), hole, 1),
    (line([-3, 0], [-2, 0]), hole, 0),
    (area(box(-2, 0, 4)), area(box(-1, -3, 2)), 1),
    (area(box(-2, 0, 4)), area(box(-1, -1, 2)), 0),
    # Nearest vertex at a subspan boundary or line end. The two long
    # lines need the final vertex against the opposite arc's interior.
    (point(0, -1), line(*[[i, abs(i)] for i in range(-8, 9)]), 1),
    (point(1, 0), line(*[[i, 0] for i in range(-13, 1)]), 1),
    (horizontal, vertical, 0.25),
    (point(180, 1), line(*[[i if i < 180 else i - 360, 0] for i in range(172, 189)]), 1),
    (point(-1, 0), area([[i, -2] for i in range(7)] + [[6, 2], [0, 2], [0, -2]]), 1),
]


def geometry_checks():
    requests, expected = [], []
    for i, (_, _, degrees) in enumerate(cases):
        d = math.radians(degrees)
        for reverse, drive in itertools.product((0, 1), ("left", "right")):
            sides = dict(left=selector(2*i + reverse), right=selector(2*i + 1 - reverse),
                         drive=drive)
            requests.append(dict(relation="intersects", **sides))
            expected.append(int(not d))
            for unit in ("rad", "deg", "m"):
                requests.append(within(0, unit, **sides))
                expected.append(int(not d))
            if d == 0:
                tests = [(1e-30, 1)]
            elif cases[i][:2] == (point(0, 1), equator):
                # Pin the computed angle at this interior foot. It is
                # one step above the conversion of one degree.
                foot = float.fromhex("0x1.1df46a2529d3ap-6")
                assert math.nextafter(foot, 0) == d
                tests = [(d, 0), (foot, 1), (math.nextafter(foot, math.inf), 1)]
            elif degrees in (90, 180):
                requests.append(within(degrees, "deg", **sides))
                expected.append(1)
                tests = [(math.nextafter(d, 0), 0), (d, 1), (math.nextafter(d, math.inf), 1)]
            else:
                delta = min(d * 1e-6, 1e-14)
                tests = [(d - delta, 0), (d + delta, 1)]
            for angle, n in tests:
                requests.append(within(angle, **sides))
                expected.append(n)
    counts(requests, expected)


def roles(values):
    all_rows = dict(path=["label"], eq="all")
    queries, expected = [], []
    for drive, result, limit, directed in itertools.product(
            ("left", "right"), ("left", "right", "pairs"), (0, 2, 100), (False, True)):
        q = within(360, "deg", left=all_rows, drive=drive, result=result, limit=limit)
        if directed:
            q["right"] = all_rows
        queries.append(q)
        if result == "pairs":
            expected.append([(i, j) for i in values for j in values if i != j and (directed or i < j)])
        else:
            expected.append(values)
    results = db("join", request=queries)
    assert len(queries) == len(results)
    for q, rows, r in zip(queries, expected, results):
        if q["result"] == "pairs":
            got = [(p["left"]["ordinal"], p["right"]["ordinal"]) for p in r["matches"]]
        else:
            got = [m["ordinal"] for m in r["matches"]]
        assert got == rows[:q["limit"]] and r["total"] == len(rows), (q, rows, r)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    declaration = root / "config"
    text = dict(paths=[["label"]], analyzer="unicode18-v1", policy="osa-v1")
    earth = dict(distance=dict(radius_metres=6371000))
    mars = dict(distance=dict(radius_metres=3390000))
    load("geometry", [g for a, b, _ in cases for g in (a, b)], earth)
    geometry_checks()
    db("merge")
    db("audit")
    geometry_checks()

    # Disjoint chart boxes; only the distance passes can authorize a
    # match. Verify actual pruning and cache reuse, not just the total.
    load("subspans", [horizontal, vertical], earth, 1)
    for reverse, drive in itertools.product((0, 1), ("left", "right")):
        sides = dict(left=selector(reverse), right=selector(1 - reverse), drive=drive)
        miss, hit = db("join", request=[within(x, "deg", **sides) for x in (0.24999, 0.25001)])
        assert (miss["total"], hit["total"]) == (0, 1)
        for row in (miss, hit):
            s = row["stats"]
            sub = s["refinement"]
            assert s["edge_pairs"] == 0 and sub["hits"] > 0
            assert min(sub["skipped_vertex_arcs"], sub["skipped_vertex_pairs"]) > 0
            assert s["interior_angles"] > 0
        s = miss["stats"]
        assert s["vertex_pairs"] + s["refinement"]["skipped_vertex_pairs"] == 17 * 17
        assert s["vertex_arcs"] + s["refinement"]["skipped_vertex_arcs"] == 2 * 16 * 17

    points = [point(x, 0) for x in (0, 1, 90, -90, 180)]
    args = dict(left=selector(0), right=selector(1))
    for name, config in [("plain", None), ("flat", text), ("nested", dict(text=text))]:
        load(name, points, config)
        counts([within(2, "deg", **args), within(0.01, **args)], [1, 0])
        for unit in ("m", "km", "ft"):
            db("join", request=within(0, unit, **args), error="distance_unconfigured")
        suffix = "1" if config is None else "2"
        assert (directory / "CURRENT").read_bytes()[:8] == ("SPHINV0" + suffix).encode()
        assert segment().read_bytes()[:8] == ("SPHERE1" + suffix).encode()

    for name, config, answer in [("earth", earth, 0), ("mars", mars, 1),
                                 ("both", dict(earth, text=text), 0)]:
        load(name, points, config, 2)
        for step in ("split", "masked", "compact"):
            if step == "masked":
                db("delete", request=[3])
            if step == "compact":
                db("merge")
            db("audit")
            inv, = db("inspect")
            assert inv["distance"] == config["distance"]
            assert (directory / "CURRENT").read_bytes()[:8] == b"SPHINV03"
            assert segment().read_bytes()[:8] == b"SPHERE13"
            roles([1, 2, 3, 4, 5] if step == "split" else [1, 2, 4, 5])
            counts([within(x, u, **args) for x, u in [(100, "km"), (100000, "m"), (300000, "ft")]],
                   [answer] * 3)
    for unit, x, error in [("mi", 1, "distance_unit"), ("m", -1, "distance_value"),
                           ("m", "0", "distance_value"), ("km", 1e308, "distance_overflow"),
                           ("ft", 5e-324, "distance_underflow")]:
        db("join", request=within(x, unit, **args), error=error)
    db("join", request=dict(relation="within", **args), error="distance")
    db("join", request=dict(within(0, **args), relation="intersects"), error="join_member")
    db("join", request=dict(relation="within", distance=dict(value=1, unit="m", extra=3), **args),
       error="distance")
    for radius in (0, -1):
        declaration.write_text(json.dumps(dict(distance=dict(radius_metres=radius))))
        call("init", root / "bad", declaration, error="radius_metres")
    for bad in (dict(distance=None), dict(earth, text=None), dict(earth, extra=True),
                dict(distance=dict(radius_metres=1, extra=2))):
        declaration.write_text(json.dumps(bad))
        call("init", root / "bad", declaration, error="directory_config")

    # A saved bound must admit disjoint boxes within the threshold.
    # The third driver can use a probe that both prior drivers missed.
    load("bounds", [point(x, 0) for x in (0, 0, 3, 1, 4)])
    any_row = dict(path=["label"], eq="all")
    q = within(1.1, "deg", left=any_row)
    response, = db("join", request=q)
    assert response["stats"]["bounds_hits"] > 0
    assert [(m["left"]["ordinal"], m["right"]["ordinal"])
            for m in response["matches"]] == [(1, 2), (1, 4), (2, 4), (3, 5)]

    load("lines", [point(0, 0), point(0, 0), line([15, 0], [1, 0]), point(30, 0)])
    response, = db("join", request=q)
    assert response["stats"]["bounds_hits"] > 0
    assert [(m["left"]["ordinal"], m["right"]["ordinal"])
            for m in response["matches"]] == [(1, 2), (1, 3), (2, 3)]

    # The first driver rejects from the stored root, the second from the
    # saved root. The third needs the actual geometry at the near endpoint.
    load("root", [point(0, 0), point(0, 0), point(10, 0), line([11, 0], [10, 0])])
    response, = db("join", request=dict(q, right=selector(3)))
    stats = response["stats"]
    assert stats["header_rejects"] == 1 and stats["bounds_hits"] == 2
    assert stats["probe_decodes"] == 1 and stats["distinct_probes"] == 1
    assert [(m["left"]["ordinal"], m["right"]["ordinal"])
            for m in response["matches"]] == [(3, 4)]

    for name, config in [("radius", earth), ("combined", dict(earth, text=text))]:
        load(name, points, config, 2)
        db("merge")
        full = segment().read_bytes()
        db("delete", request=[3])
        db("merge")
        compact = segment().read_bytes()
        load(name + "Full", points, config)
        assert full == segment().read_bytes()
        load(name + "Compact", points[:2] + [None] + points[3:], config)
        assert compact == segment().read_bytes()

    # Distance and the other side cannot reduce a text candidate count.
    words = dict(path=["label"], query="all", analyzer="unicode18-v1", edits="exact",
                 max_expansions=5, max_candidates=4)
    for drive in ("left", "right"):
        q = within(2, "deg", left=selector(0), right=dict(text=words), drive=drive)
        counts([q], [1])
        low = dict(q, right=dict(text=dict(words, max_candidates=3)))
        db("join", request=low, error="text_candidates")

    # Substitute a well formed segment with the same rows and a different radius.
    load("first", points, earth)
    first = segment()
    load("second", points, mars)
    segment().write_bytes(first.read_bytes())
    db("inspect", error="segment_config")
    db("merge", error="segment_config")
    print(len(cases), "geometry cases, thresholds, roles, units and directory checks passed")

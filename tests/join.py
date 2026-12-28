"""Run with python3 tests/join.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()


def call(*args, request=None, ok=True):
    p = subprocess.run([exe, *map(str, args)], input=json.dumps(request).encode(),
                       capture_output=True, timeout=30)
    assert p.returncode == (0 if ok else 2), (args, p.stdout[:200], p.stderr[:200])
    return [json.loads(line) for line in p.stdout.splitlines()]


def point(x, y):
    return dict(type="Point", coordinates=[x, y])


def line(*coords):
    return dict(type="LineString", coordinates=coords)


def square(x, y, size):
    return [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]


def area(*members):
    return dict(type="MultiPolygon", coordinates=members)


def condition(value, name="group"):
    return dict(path=[name], eq=value)


def join(left, right=None, **options):
    q = dict(left=left, relation="intersects", **options)
    if right is not None:
        q["right"] = right
    return q


def feature(g, props):
    return dict(type="Feature", properties=props, geometry=g)


box = area([square(0, 0, 10)])
island = area([square(4, 4, 2)], [square(0, 0, 10), square(2, 2, 6)[::-1]])
equator = line([-1, 0], [1, 0])
cap = [[-135, 85], [-45, 85], [45, 85], [135, 85], [-135, 85]]
hole = [[-135, 88], [-45, 88], [45, 88], [135, 88], [-135, 88]][::-1]
face_boundary = area([square(42, 0, 6)])
# The long west edge closes this ring. Its endpoint is not the first
# point of the other member that follows it in the geometry column.
rim = ([[i, 0] for i in range(6)] + [[5, i] for i in range(1, 5)]
       + [[i, 4] for i in range(4, -1, -1)] + [[0, 0]])
closed = area([rim], [square(7, 0, 1)])
cases = [
    (closed, line([-1, 2], [1, 2]), True),
    (closed, line([-1, 2], [0, 2]), True),
    (closed, line([-1, 5], [0, 4]), True),
    (closed, line([-1, 2], [-0.001, 2]), False),
    (closed, line([0.2, 2], [1, 2]), True),
    (closed, line([6, 1], [6, 2]), False),
    (area([rim, square(1, 1, 2)[::-1]]), line([1.1, 2], [2, 2]), False),
    (point(0, 90), area([cap]), True),
    (point(0, 90), area([cap, hole]), False),
    (area([square(46, 1, 1)]), face_boundary, True),
    (line([46, 2], [47, 2]), face_boundary, True),
    (point(0, 0), point(0, 0), True),
    (point(0, 0), point(1e-10, 0), False),
    (point(-180, 15), point(180, 15), True),
    (point(-10, 90), point(110, 90), True),
    (point(45, 0), line([44, 0], [46, 0]), True),
    (point(0, 0), equator, True),
    (point(1, 0), equator, True),
    (point(0, 1e-14), equator, False),
    (point(180, 0), equator, False),
    (point(50, 0), line([0, 0], [-59, 0], [59, 0]), True),
    (point(5, 5), island, True),
    (point(3, 3), island, False),
    (point(2, 2), island, True),
    (point(3, 0), box, True),
    (point(3, -1e-13), box, False),
    (point(-175, -5), box, False),
    (equator, line([0, -1], [0, 1]), True),
    (equator, line([180, -1], [180, 1]), False),
    (equator, line([2, 0], [0, 0]), True),
    (equator, line([1, 0], [2, 0]), True),
    (equator, line([1.00000001, 0], [2, 0]), False),
    (line([44, 0], [46, 0]), line([45, 1], [45, -1]), True),
    (line([179, 0], [-179, 0]), line([180, -1], [180, 1]), True),
    (line([0, 89], [180, 89]), line([90, 89], [-90, 89]), True),
    (line([-1, 5], [11, 5]), box, True),
    (line([3, 3], [4, 4], [3, 3]), box, True),
    (line([3, 3], [3, 7]), island, False),
    (line([3, 3], [5, 5]), island, True),
    (line([-1, 0], [11, 0]), box, True),
    (area([square(10, 0, 2)]), box, True),
    (area([square(10, 10, 1)]), box, True),
    (area([square(1, 1, 2)]), box, True),
    (area([square(9, 9, 2)]), box, True),
    (area([square(11, 0, 1)]), box, False),
    (area([square(3, 3, 0.5)]), island, False),
    (area([square(4.5, 4.5, 0.5)]), island, True),
    (area([square(11, 0, 1)], [square(4.5, 4.5, 0.5)]), island, True),
]


def load(rows, batch):
    path = Path(tmp) / "input"
    path.write_bytes(b"".join(b"\x1e" + json.dumps(x).encode() + b"\n" for x in rows))
    call("init", directory)
    receipt, = call("db", directory, "add", path, "one", batch)
    assert receipt["rejected"] == 0, receipt


def queries(requests):
    a = call("db", directory, "join", request=requests)
    assert len(a) == len(requests)
    for request, answer in zip(requests, a):
        stats = answer["stats"]
        work = stats["traversal"]
        assert stats["header_rejects"] <= stats["bounds_hits"]
        sub = stats["refinement"]
        assert sub["replacements"] <= sub["fits"]
        assert sub["rejects"] <= sub["fits"] + sub["hits"]
        assert sub["rejects"] <= (
            sub["skipped_edge_pairs"] + sub["skipped_vertex_pairs"] + sub["skipped_vertex_arcs"])
        if request["relation"] == "intersects" or not request["distance"]["value"]:
            assert sub["skipped_vertex_pairs"] == sub["skipped_vertex_arcs"] == 0
        assert work["pruned_postings"] == stats["pruned_postings"]
        spans = work["resident_postings"] + work["terminal_postings"]
        assert work["postings"] == spans + work["pruned_postings"] + work["geographic_postings"]
        unread = stats["unread_span_postings"] + stats["unread_later_postings"]
        assert spans == stats["candidates"] + unread
        assert work["cells"] >= 6 * work["searches"]
        if "right" in request:
            assert work["searches"] + stats["skipped_probe_segments"] == (
                stats["driver_decodes"] * stats["probe_segments"])
        if "right" in request and request.get("result") == request.get("drive", "left"):
            assert stats["matches"] <= stats["witness_comparisons"] <= stats["comparisons"]
        else:
            assert unread == stats["skipped_probe_segments"] == stats["witness_comparisons"] == 0
        if request.get("segment_stats"):
            parts = answer["segments"]
            assert len({p["segment"] for p in parts}) == len(parts)
            for key, n in work.items():
                assert sum(p["traversal"][key] for p in parts) == n
            for key in ("probe_rows", "candidates", "comparisons"):
                assert sum(p[key] for p in parts) == stats[key]
        else:
            assert "segments" not in answer
    return a


def roles(l, r, pairs):
    requests, answers = [], []
    incident = {x for pair in pairs for x in pair}
    left = sorted(incident if r is None else {x for x, _ in pairs})
    right = sorted(incident if r is None else {x for _, x in pairs})
    for drive in ["left", "right"]:
        for form, expected in [("pairs", pairs), ("left", left), ("right", right)]:
            for limit in [0, 1, 3, 100]:
                requests.append(join(l, r, drive=drive, result=form, limit=limit))
                answers.append((expected, limit, form))
    for got, (expected, limit, form) in zip(queries(requests), answers):
        if form == "pairs":
            result = [(m["left"]["ordinal"], m["right"]["ordinal"]) for m in got["matches"]]
            assert got["stats"]["matches"] == len(expected)
        else:
            result = [m["ordinal"] for m in got["matches"]]
        assert got["total"] == len(expected) and result == expected[:limit], (got, expected)
        s = got["stats"]
        skipped = s["ordered_skips"] + s["settled_skips"] + s["bounds_hits"]
        assert s["eligible"] == skipped + s["cache_hits"] + s["probe_decodes"]
        assert s["cache_hits"] + s["probe_decodes"] == s["cap_rejects"] + s["box_rejects"] + s["comparisons"]
        assert s["candidates"] >= s["live_candidates"] >= s["eligible"] >= s["comparisons"]
        assert s["left_ns"] + s["right_ns"] + s["probe_setup_ns"] + s["traversal_ns"] <= s["ns"]
        assert s["ranges_ns"] <= s["traversal_ns"]


with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp) / "geometry"
    features, requests, expected, literals = [], [], [], []
    for i, (a, b, hit) in enumerate(cases):
        features.extend([feature(a, dict(group=2*i)), feature(b, dict(group=2*i+1))])
        for left, right in [(2*i, 2*i+1), (2*i+1, 2*i)]:
            literals.append(dict(condition(right), intersects=features[left]["geometry"]))
            for drive in ["left", "right"]:
                requests.append(join(condition(left), condition(right), drive=drive))
                expected.append((i, hit, left))
    load(features, 5)
    for step in ["split", "merged"]:
        if step == "merged":
            call("db", directory, "merge")
        direct = call("db", directory, "verify", request=literals)
        for got, (i, hit, left) in zip(queries(requests), expected, strict=True):
            assert got["total"] == int(hit), (step, i, cases[i], got)
            assert direct[left]["matches"] == [m["right"] for m in got["matches"]]

    directory = Path(tmp) / "roles"
    features = [feature(point(0, 0), dict(group=tags)) for tags in
                [["a", "a", "b"], ["a", "b"], "b", "a", "a"]]
    features += [feature(point(1, 0), dict(group="a"))]
    for f in features[:3]:
        f["id"] = 42
    load(features, 2)
    a, b = condition("a"), condition("b")
    for step in ["split", "masked", "compacted"]:
        if step == "masked":
            call("db", directory, "delete", request=[2, 5])
        if step == "compacted":
            call("db", directory, "merge")
        x = [1, 2, 4, 5] if step == "split" else [1, 4]
        y = [1, 2, 3] if step == "split" else [1, 3]
        roles(a, b, [(i, j) for i in x for j in y if i != j])
        roles(a, None, [(i, j) for i in x for j in x if i < j])
        roles(a, a, [(i, j) for i in x for j in x if i != j])
        roles(a, condition("absent"), [])
        for drive in ["left", "right"]:
            empty, = queries([join(a, condition("absent"), drive=drive)])
            assert empty["stats"]["scanned_postings"] == 0
            assert empty["stats"]["probe_setup_ns"] == empty["stats"]["traversal_ns"] == 0
        response, = queries([join(a, b)])
        pair = response["matches"][0]
        assert pair["left"]["id"] == pair["right"]["id"] == 42
        assert pair["left"]["row"] == 0 and pair["left"]["ordinal"] == 1
        if step == "masked":
            assert response["stats"]["driver_rows"] == 3
            assert response["stats"]["probe_rows"] == 2

    for bad in [{}, dict(left=a), join(a, drive="either"), join(a, result="both"),
                join(a, limit=-1), join(a, unknown=1), join({}, b), join(a, dict(path=["x"])),
                join(dict(path=[], eq=0)), join(a, condition([])), dict(join(a), relation="within")]:
        call("db", directory, "join", request=bad, ok=False)
    # Coincident rows occupy one cell. A deletion inside the cell is
    # still applied even when the cell cannot be skipped as a whole.
    directory = Path(tmp) / "dense"
    load([feature(point(1, 1), dict(group="a")) for _ in range(133)], 150)
    call("db", directory, "delete", request=[1, 64, 65, 129])
    live = [n for n in range(1, 134) if n not in (1, 64, 65, 129)]
    roles(a, None, [(x, y) for x in live for y in live if x < y])
    response, = queries([join(a, limit=1)])
    assert response["stats"]["live_candidates"] < response["stats"]["candidates"]

    # The points share a cell and pass the padded chord test, but
    # only the last probe meets the third driver. A saved box must
    # be compared with the current driver, not the preceding one.
    directory = Path(tmp) / "bounds"
    features = [feature(point(x, 0), dict(group="a")) for x in (0, 0, 1e-13)]
    features += [feature(point(0, 0), dict(group="b")) for _ in range(130)]
    features.append(feature(point(1e-13, 0), dict(group="b")))
    load(features, 150)
    roles(a, b, [(i, j) for i in (1, 2) for j in range(4, 134)] + [(3, 134)])
    response, = queries([join(a, b)])
    assert response["stats"]["bounds_hits"] > 0
    assert response["stats"]["probe_decodes"] == 131
    assert response["stats"]["header_rejects"] == 0

    # A cold root excludes the first point and its saved copy excludes
    # the second. The same polygon contains the third point and touches
    # the fourth. The last point lies just outside the decoded box.
    directory = Path(tmp) / "contact-root"
    features = [feature(point(x, y), dict(group="a")) for x, y in
                [(0, 0), (0, 0), (11, 1), (10, 0), (9.99, 1)]]
    features += [feature(area([square(10, 0, 2)]), dict(group="b"))]
    load(features, 5)
    for drive in ("left", "right"):
        q = join(a, b, drive=drive)
        zero = dict(q, relation="within", distance=dict(value=0, unit="deg"))
        for got in queries([q, zero]):
            assert [(m["left"]["ordinal"], m["right"]["ordinal"])
                    for m in got["matches"]] == [(3, 6), (4, 6)]
            s = got["stats"]
            assert s["header_rejects"] == int(drive == "left")
            if drive == "left":
                assert s["probe_decodes"] == 1 and s["bounds_hits"] == 3

    # Reach the closing edge via leaf refinement, not containment.
    directory = Path(tmp) / "leaf-closure"
    load([feature(closed, dict(group="a")), feature(line([-1, 2], [1, 2]), dict(group="b"))], 1)
    for drive in ("left", "right"):
        q = join(a, b, drive=drive)
        for answer in queries([q, dict(q, relation="within", distance=dict(unit="deg", value=0))]):
            s = answer["stats"]
            assert answer["total"] == 1 and s["refinement"]["fits"] > 0
            assert s["edge_pairs"] > 0

    # The same segment-local row and feature ID can refer to different
    # shapes. Force repeated subspans, then delete and change their owners.
    directory = Path(tmp) / "leaf-cache"
    shifted = area([[[x + 10, y] for x, y in rim]])
    features = [feature(g, dict(group=group)) for group, g in (
        ("a", closed), ("a", shifted), ("b", line([-1, 2], [1, 2])),
        ("b", line([-1, 1], [1, 1])), ("b", line([9, 2], [11, 2])),
        ("b", line([9, 1], [11, 1])))]
    for f in features:
        f["id"] = 42
    load(features, 1)
    for step in ("split", "masked", "compacted"):
        if step == "masked":
            call("db", directory, "delete", request=[3])
        if step == "compacted":
            call("db", directory, "merge")
        for drive in ("left", "right"):
            q = join(a, b, drive=drive)
            for answer in queries([q, dict(q, relation="within", distance=dict(unit="deg", value=0))]):
                assert answer["stats"]["refinement"]["hits"] > 0
                got = [(r["left"]["ordinal"], r["right"]["ordinal"]) for r in answer["matches"]]
                assert got == ([(1, 3)] if step == "split" else []) + [(1, 4), (2, 5), (2, 6)]

    # A line spanning 59 degrees needs the full chord at its far end.
    # Give the traversal enough postings to subdivide the face.
    directory = Path(tmp) / "reach"
    long_line = line(*[[59 * i / 1100, 0] for i in range(1101)])
    features = [feature(long_line, dict(group="a"))]
    features += [feature(point(x / 10, 0), dict(group="b")) for x in range(550, 621)]
    load(features, 100)
    roles(a, b, [(1, j) for j in range(2, 43)])

    # The first resident is a witness. Leave another resident in that
    # span, terminal postings in a later span, and a segment unvisited.
    # Both the distant eligible cluster and the ineligible cluster occupy
    # nonempty cells, but only the first can be pruned geographically.
    directory = Path(tmp) / "accounting"
    features = [feature(point(0, 0), dict(group="a"))]
    features += [feature(line([0, 0], [10, 0]), dict(group="b")) for _ in range(2)]
    features += [feature(point(0, 0), dict(group="b")) for _ in range(6)]
    features += [feature(point(140, 0), dict(group="b")) for _ in range(10)]
    features += [feature(point(-90, 0), dict(group="c")) for _ in range(7)]
    load(features + [feature(point(0, 0), dict(group="b"))], len(features))
    first, all_pairs = queries([join(a, b, result="left", segment_stats=True),
                                join(a, b, segment_stats=True)])
    assert first["total"] == 1 and all_pairs["total"] == 9
    s = first["stats"]
    assert s["traversal"]["resident_postings"] == 2
    assert s["traversal"]["geographic_postings"] == 10
    assert s["pruned_postings"] >= 7
    assert s["unread_span_postings"] == s["skipped_probe_segments"] == 1
    assert s["unread_later_postings"] >= 6
    assert first["segments"][1]["traversal"]["searches"] == 0
    assert all_pairs["segments"][1]["traversal"]["searches"] == 1
    call("db", directory, "join", request=join(a, b, segment_stats=1), ok=False)

    # Copying a sparse selection removes postings before traversal.
    directory = Path(tmp) / "sparse"
    load([feature(point(0, 0), dict(group=k)) for k in ["a", "b"] + ["c"] * 128], 200)
    sparse, = queries([join(a, b, segment_stats=True)])
    assert sparse["stats"]["scanned_postings"] == 130
    assert sparse["stats"]["copied_postings"] == sparse["stats"]["traversal"]["postings"] == 1
    assert not any(sparse["stats"]["cuts"].values())

    # Identical cell ids have different offsets in different lists. Change
    # which segment is sparse in the next request against the same snapshot.
    directory = Path(tmp) / "splits"
    tags = ["a"] * 24 + ["b"] * 10 + ["c"] * 478 + ["b"] * 196 + ["c"] * 4
    xs = [i % 24 - 12 for i in range(len(tags))]
    load([feature(point(x, 0), dict(group=k)) for x, k in zip(xs, tags)], 512)
    selections = ["b", "c", "b"]
    answers = queries([join(a, condition(k), segment_stats=True, limit=512) for k in selections])
    for k, got in zip(selections, answers):
        expected = [(i + 1, j + 1) for i in range(24) for j, tag in enumerate(tags)
                    if tag == k and xs[i] == xs[j]]
        pairs = [(m["left"]["ordinal"], m["right"]["ordinal"]) for m in got["matches"]]
        assert pairs == expected and got["total"] == len(pairs)
        assert got["stats"]["copied_postings"] == (10 if k == "b" else 4)
        cuts = got["stats"]["cuts"]
        assert cuts["hits"] > 0 and cuts["misses"] > 0
        assert 0 <= cuts["replacements"] < cuts["misses"]

    # A distinct driver may start at the last successful probe segment.
    # The third driver must then wrap around to the first eligible segment.
    directory = Path(tmp) / "previous"
    load([feature(point(x, 0), dict(group=k)) for x, k in
          [(0, "a"), (0, "a"), (30, "a"), (30, "b"), (0, "b"), (0, "b")]], 2)
    rows, = queries([join(a, b, result="left", segment_stats=True)])
    assert [m["ordinal"] for m in rows["matches"]] == [1, 2, 3]
    assert [p["traversal"]["searches"] for p in rows["segments"]] == [0, 2, 3]
    assert rows["stats"]["skipped_probe_segments"] == 1
    roles(a, b, [(1, 5), (1, 6), (2, 5), (2, 6), (3, 4)])

    # In a self join a row with a partner must still be available to
    # another row. Here the middle line is the only partner of either point.
    directory = Path(tmp) / "chain"
    load([feature(g, dict(group="a")) for g in [point(-1, 0), equator, point(1, 0)]], 1)
    roles(a, None, [(1, 2), (2, 3)])

    # One response must own a consistent inventory even with no segments.
    directory = Path(tmp) / "empty"
    call("init", directory)
    roles(a, b, [])
    print(len(cases), "geometry cases in both orders and both directions, role and limit checks passed")

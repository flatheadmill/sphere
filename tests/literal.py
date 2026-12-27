"""Run with python3 tests/literal.py PATH_TO_SPHERE."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
config = dict(text=dict(paths=[["name"]], analyzer="unicode18-v1", policy="osa-v1"),
              numeric=dict(paths=[["size"]]),
              groups=[dict(path=["tags"], children=[dict(name="key", kind="string"),
                                                    dict(name="value", kind="string")])])


def run(*args, req=None, error=None):
    data = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = subprocess.run([exe, *map(str, args)], input=data, capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, req, p)
        assert json.loads(p.stderr)["error"] == error, (args, req, p.stderr)
        return
    assert not p.returncode, (args, req, p.stderr)
    return [json.loads(x) for x in p.stdout.splitlines()]


def db(*args, **kw):
    return run("db", directory, *args, **kw)


def area(ring):
    return dict(type="MultiPolygon", coordinates=[[ring]])


def point(x, y):
    return dict(type="Point", coordinates=[x, y])


def line(a, b):
    return dict(type="LineString", coordinates=[a, b])


def ordinals(r):
    return [x["ordinal"] for x in r["matches"]]


ring = [[0, 0], [4, 0], [4, 2], [2, 2], [2, 4], [0, 4], [0, 0]]
region = area(ring)
park = dict(key="leisure", value="park")
props = dict(name="River Park", state="SD", size=10, tags=[park])
features = [
    (point(1, 1), props),
    (point(2, 2), props),
    (point(3, 3), props),
    (point(1, 3), dict(props, name=["River", "Park"])),
    (point(1, 1), dict(props, state="ND")),
    (point(1, 1), dict(props, size=0)),
    (point(1, 1), dict(props, tags=[dict(key="leisure", value="pool"),
                                  dict(key="name", value="park")])),
    (point(1, 1), dict(props, name="Oak Grove")),
    (line([-1, 1], [5, 1]), dict(kind="road")),
    (region, dict(kind="drawing")),
    (point(20, 20), dict(props, name="River Parks")),
]
text = dict(path=["name"], query="river park", analyzer="unicode18-v1", edits="osa-v1",
            max_expansions=3, max_candidates=3)
filtered = dict(intersects=region, exact=[dict(path=["state"], eq="SD")],
                ranges=[dict(path=["size"], gt=5)],
                exists=[dict(path=["tags"], all=[dict(child=k, eq=v) for k, v in park.items()])])


def within(g, value=0, unit="rad"):
    return dict(within=dict(geometry=g, distance=dict(value=value, unit=unit)))


def check(deleted):
    selected = [1] if deleted else [1, 2]
    bound = len(selected) + 1
    q = dict(filtered, text=dict(text, max_candidates=bound))
    requests = [dict(intersects=region), filtered, q, dict(q, limit=0),
                dict(intersects=region, text=dict(text, max_candidates=10)),
                dict(intersects=point(1, 1)), dict(intersects=line([0, 0], [4, 0])),
                dict(intersects=point(100, -70))]
    distances = []
    for request in requests:
        condition = request.copy()
        condition.update(within(condition.pop("intersects")))
        distances.append(condition)
    before, = db("inspect")
    results = db("verify", req=requests)
    again = db("query", req=requests)
    zero = db("verify", req=distances)
    for a, b in zip(results, zero, strict=True):
        assert (a["total"], a["matches"]) == (b["total"], b["matches"])
        assert "within" in b and "intersects" not in b
    expanded = dict(distances[1], **within(region, 1.1, "deg"), features=True)
    wide, = db("verify", req=expanded)
    assert ordinals(wide) == selected + [3, 4, 8]
    assert all("feature" in hit for hit in wide["matches"])
    db("query", req=dict(distances[2], text=dict(text, max_candidates=bound-1)),
       error="text_candidates")
    both = dict(relation="intersects", left=distances[2], right=within(point(2, 2)))
    pairs, = db("join", req=both)
    assert "left_within" in pairs and "right_within" in pairs
    assert [(m["left"]["ordinal"], m["right"]["ordinal"])
            for m in pairs["matches"]] == [(i, 10) for i in selected]
    assert db("inspect") == [before]
    for a, b in zip(results, again, strict=True):
        assert a["total"] == b["total"] and a["matches"] == b["matches"]
        s = a["intersects"]
        assert s["range_postings"] >= s["candidates"] >= s["live_candidates"] >= s["eligible"]
        assert s["geometry_decodes"] == s["eligible"] + s["direct_rows"]
        assert s["geometry_decodes"] == s["cap_rejects"] + s["box_rejects"] + s["comparisons"]
        assert s["comparisons"] >= s["matches"]
        if "text" in a:
            assert s["matches"] == a["text"]["candidates"]
            assert s["geometry_decodes"] == a["text"]["geometry_decodes"]
        else:
            assert s["matches"] == a["total"]
    bare, exact, fuzzy, count, words, single, edge, empty = results
    assert ordinals(bare) == selected + [4, 5, 6, 7, 8, 9, 10]
    assert ordinals(exact) == selected + [4, 8]
    assert ordinals(fuzzy) == selected
    assert fuzzy["text"]["expansions"] == 3 and fuzzy["text"]["candidates"] == bound
    assert count["total"] == len(selected) and not count["matches"]
    assert ordinals(words) == selected + [5, 6, 7]
    # The line between equal latitudes bows north of the point.
    assert ordinals(single) == [1, 5, 6, 7, 8, 10], ordinals(single)
    assert ordinals(edge) == [10] and not empty["total"]

    interval = dict(path=["size"], gte=0)
    one, many = db("verify", req=[dict(intersects=region, range=interval),
                                   dict(intersects=region, ranges=[interval])])
    assert ordinals(one) == ordinals(many) == selected + [4, 5, 6, 7, 8]
    assert one["range"]["geometry_decodes"] == 0 < one["intersects"]["geometry_decodes"]

    # The drawing itself is a hit for a literal. A stored join
    # excludes the pair consisting of the drawing and itself.
    stored = dict(relation="intersects", left=dict(path=["kind"], eq="drawing"),
                  right=dict(path=["visible"], eq=True), result="right")
    for drive in ["left", "right"]:
        hits, same = db("join", req=[dict(stored, drive=drive),
                                      dict(stored, drive=drive, right=stored["left"])])
        assert ordinals(hits) == ordinals(bare)[:-1]
        assert same["total"] == 0 and same["stats"]["ordered_skips"] == 1

    db("query", req=dict(q, text=dict(text, max_candidates=bound-1)), error="text_candidates")
    # The last segment contributes a word, not a candidate. Its
    # expansion still counts after an earlier candidate overflow.
    short = dict(text, max_expansions=2, max_candidates=1)
    db("query", req=dict(q, text=short), error="text_expansions")
    db("query", req=dict(q, text=short, intersects=point(100, -70)), error="text_expansions")
    check_joins(q, selected, bound, fuzzy)


def check_joins(q, selected, bound, fuzzy):
    # The road starts outside the drawing. The two supplied points
    # select the road and the drawing at different places.
    start = dict(intersects=point(-1, 1))
    corner = dict(intersects=point(2, 2))
    drawing = dict(path=["kind"], eq="drawing")
    near = dict(relation="within", distance=dict(value=1.5, unit="deg"))
    touch = dict(relation="intersects")
    at_corner = [n for n in selected if n == 2] + [10]
    for drive in ("left", "right"):
        def join(left, relation=touch, **options):
            return dict(relation, drive=drive, left=left, **options)

        crossing, nearby, same, combined = db("join", req=[
            join(start, right=corner), join(corner, near, right=start),
            join(corner), join(drawing, right=q, result="right")])
        assert [(p["left"]["ordinal"], p["right"]["ordinal"])
                for p in crossing["matches"]] == [(9, 10)]
        assert crossing["left_intersects"]["matches"] == 1
        assert crossing["right_intersects"]["matches"] == len(at_corner)
        assert "intersects" not in crossing
        assert [(p["left"]["ordinal"], p["right"]["ordinal"])
                for p in nearby["matches"]] == [(n, 9) for n in at_corner]
        assert nearby["left_intersects"]["matches"] == len(at_corner)
        assert nearby["right_intersects"]["matches"] == 1
        assert [(p["left"]["ordinal"], p["right"]["ordinal"])
                for p in same["matches"]] == [(n, 10) for n in at_corner if n != 10]
        assert same["total"] == len(at_corner) - 1
        assert same["left_intersects"]["matches"] == len(at_corner)
        assert "right_intersects" not in same

        # Explicit sides give both orders, but still exclude the same row.
        visible = dict(path=["visible"], eq=True)
        both, left, right = db("join", req=[
            join(corner, right=corner),
            join(visible, right=start, result="left"),
            join(start, right=visible, result="right")])
        assert [(p["left"]["ordinal"], p["right"]["ordinal"])
                for p in both["matches"]] == [(a, b) for a in at_corner for b in at_corner if a != b]
        assert ordinals(left) == ordinals(right) == [10]

        assert ordinals(combined) == selected
        assert "left_intersects" not in combined
        for key, value in fuzzy["intersects"].items():
            if not key.endswith("_ns"):
                assert combined["right_intersects"][key] == value
        assert combined["right_text"]["candidates"] == bound

        short = dict(q, text=dict(q["text"], max_candidates=bound-1))
        none = dict(intersects=point(100, -70))
        db("join", req=join(none, right=short, limit=0), error="text_candidates")
        db("join", req=join(short, right=none), error="text_candidates")


def invalid():
    for geometry, reason in [
        (None, "expected_geometry"), (dict(type="Feature", geometry=region), "coordinates"),
        (dict(type="Polygon", coordinates=[ring]), "unsupported_geometry"),
        (dict(type="MultiPoint", coordinates=[[0, 0]]), "unsupported_geometry"),
        (dict(region, more=True), "extra_geometry_member"),
        (point(190, 0), "coordinate_range"), (area(ring[:-1]), "open_ring"),
        (area(ring[::-1]), "winding"), (line([0, 0], [80, 0]), "unsupported_extent"),
        (area([[0, 0], [2, 2], [0, 2], [2, 0], [0, 0]]), "self_intersection"),
    ]:
        db("query", req=dict(intersects=geometry, limit=0), error=reason)
        db("join", req=dict(left=filtered, right=dict(intersects=geometry),
                            relation="intersects"), error=reason)
    db("query", req=b'{"intersects":{"type":"Point","coordinates":[],"coordinates":[0,0]}}',
       error="duplicate_key")
    for cap in [dict(center=[0, 0]), dict(radians=1), dict(center=[0, 0], radians=1)]:
        db("query", req=dict(cap, intersects=region), error="spatial_condition")
        db("join", req=dict(left=dict(filtered, **cap), relation="intersects"),
           error="spatial_condition")
    for option in (dict(limit=1), dict(features=True)):
        db("join", req=dict(left=dict(filtered, **option), relation="intersects"), error="condition")
    db("join", req=dict(left=dict(center=[0, 0], radians=1), relation="intersects"),
       error="condition")
    db("join", req=b'{"relation":"intersects","left":{"intersects":null,"intersects":null}}',
       error="duplicate_key")


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "index"
    settings = root / "config.json"
    settings.write_text(json.dumps(config))
    run("init", directory, settings)
    invalid()
    for extra in [dict(intersects=region), dict(center=[0, 0]), dict(radians=1)]:
        db("query", req=dict(within(region), **extra), error="spatial_condition")
    db("query", req=within(region, 200, "ft"), error="distance_unconfigured")
    db("query", req=within(region, -1), error="distance_value")
    db("query", req=dict(within=dict(geometry=region)), error="distance")
    db("query", req=dict(within={}), error="within_geometry")
    db("query", req=dict(within=dict(within(region)["within"], other=0)), error="within_member")
    db("query", req=within(point(0, 91)), error="coordinate_range")
    assert db("query", req=dict(intersects=region))[0]["total"] == 0
    with (root / "input").open("wb") as stream:
        for g, p in features:
            feature = dict(type="Feature", id="duplicate", geometry=g, properties=dict(p, visible=True))
            stream.write(b'\x1e' + json.dumps(feature).encode() + b'\n')
    run("ingest", root / "input", root / "data.sphere")
    run("query", root / "data.sphere", req=dict(intersects=region), error="center")
    receipt, = db("add", root / "input", "one", 1)
    assert not receipt["rejected"]
    for step in ["split", "merged", "masked", "compacted"]:
        if step == "masked":
            db("delete", req=[2])
        if step in ["merged", "compacted"]:
            db("merge")
        check(step in ["masked", "compacted"])
    # All anchors coincide. The first selection is small enough to
    # skip the index. The second fits only after counting postings.
    # The third uses the cell ranges.
    directory = root / "choices"
    run("init", directory, settings)
    with (root / "points").open("wb") as stream:
        for count in (2, 12, 32):
            for i in range(512):
                name = "River Parks" if count == 32 else "River Park"
                f = dict(type="Feature", geometry=point(1, 1),
                         properties=dict(name=name, keep=i < count))
                stream.write(b'\x1e' + json.dumps(f).encode() + b'\n')
    db("add", root / "points", "points", 512)
    expected = [1, 2, *range(513, 525), *range(1025, 1057)]
    for step in ("split", "masked", "compacted"):
        if step == "masked":
            gone = [1, 513, 1025]
            db("delete", req=gone)
            expected = [i for i in expected if i not in gone]
        if step == "compacted":
            db("merge")
        q = dict(intersects=region, path=["keep"], eq=True,
                 text=dict(text, max_candidates=len(expected)))
        r, none = db("verify", req=[q, dict(q, path=["missing"])])
        assert ordinals(r) == expected and r["text"]["candidates"] == len(expected)
        assert not none["total"] and not none["intersects"]["ranges"]
        near = dict(q)
        near.update(within(near.pop("intersects"), 0.1))
        selected, all_rows = db("verify", req=[near, dict(within(region), limit=0)])
        assert ordinals(selected) == expected
        assert selected["within"]["bulk"] > 0
        assert selected["within"]["headers"] == selected["within"]["direct"]
        assert all_rows["total"] == (1536 if step == "split" else 1533)
        assert all_rows["within"]["bulk"] >= all_rows["total"]
        s = r["intersects"]
        assert s["direct_bytes"] == 18 * s["direct_rows"]
        assert s["geometry_decodes"] == s["eligible"] + s["direct_rows"] == len(expected)
        if step == "compacted":
            assert s["direct_segments"] == 1 and s["cell_segments"] == 0
            assert s["range_postings"] == 1533 and s["candidates"] == 0
        else:
            assert s["direct_segments"] == 2 and s["cell_segments"] == 1
            assert s["range_postings"] == 1024 and s["candidates"] == 512
            assert s["eligible"] == (32 if step == "split" else 31)
        short = dict(text, max_candidates=len(expected)-1)
        db("query", req=dict(q, text=short, limit=0), error="text_candidates")
        short = dict(text, max_candidates=1, max_expansions=2)
        db("query", req=dict(q, text=short), error="text_expansions")
    directory = root / "rays"
    settings.write_text(json.dumps(dict(distance=dict(radius_metres=6371000))))
    run("init", directory, settings)
    # The long bottom crosses three leaves. Include its first and
    # last vertices, an exterior point on its line, and both sides.
    chain = [[i, 0] for i in range(-21, 22)] + [[21, 10], [-21, 10], [-21, 0]]
    boxes = [area(chain), point(0, 5), point(0, -1)]
    with (root / "rings").open("wb") as stream:
        for g in boxes:
            f = dict(type="Feature", geometry=g, properties={})
            stream.write(b'\x1e' + json.dumps(f).encode() + b'\n')
    receipt, = db("add", root / "rings", "rings", 10)
    assert not receipt["rejected"]
    for x, y, expected in [(-21, 0, [1]), (21, 0, [1]), (0, 0, [1]),
                           (-22, 0, []), (0, 5, [1, 2]), (0, -1, [3])]:
        answer, = db("verify", req=within(point(x, y), 200, "ft"))
        assert ordinals(answer) == expected
    interior, = db("verify", req=within(point(0, 5)))
    assert interior["within"]["ray_nodes"] > 1
    for radius, expected in [(100, [1, 2]), (120, [1, 2, 3])]:
        answer, = db("verify", req=within(boxes[0], radius, "km"))
        assert ordinals(answer) == expected
    print("literal admission, membership, candidate limits and stored comparisons passed")

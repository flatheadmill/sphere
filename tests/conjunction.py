"""Run with python3 tests/conjunction.py PATH_TO_SPHERE."""
import itertools
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


exe = Path(sys.argv[1]).resolve()
history = dict(path=["history"], children=[dict(name="year", kind="number"),
                                           dict(name="crop", kind="string")])
settings = dict(text=dict(paths=[["owner"]], analyzer="unicode18-v1", policy="osa-v1"),
                groups=[history], numeric=dict(paths=[["acres"], ["value"]]),
                distance=dict(radius_metres=6371000))
corn = dict(year=2020, crop="corn")
parcel = dict(state="SD", zone="AG", acres=5, value=100000, history=[corn], owner="River Farm")
line = dict(kind="line", network="north", number="14")

# Equatorial points. The third parcel is near a line but touches neither.
# A different network uses the same number and touches the third parcel.
features = [
    (0, parcel),
    (0, dict(parcel, owner="River Farms")),
    (0.001, dict(parcel, owner="River Farms")),
    (0, dict(parcel, owner=["River", "Farm"])),
    (0, dict(parcel, state="ND", owner="Rivers Farm")),
    (0, dict(parcel, zone="RC")),
    (0, dict(parcel, acres=4)),
    (0, dict(parcel, value=200000)),
    (0, dict(parcel, history=[dict(year=2019, crop="corn"), dict(year=2020, crop="oats")])),
    (0, dict(parcel, owner="Oak Farm")),
    (1, parcel),
    (0, line),
    (0.0014, line),
    (0.001, dict(line, network="south")),
    (0.001, dict(line, number="15")),
    (0.001, dict(line, kind="road")),
    (0, dict(acres=[3, 12, "3"], state=["ND", "SD"])),
    (0, dict(acres=3, other=None)),
]


def db(*args, req=None, error=None):
    data = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = subprocess.run([exe, "db", directory, *map(str, args)], input=data,
                       capture_output=True, timeout=30)
    if error:
        assert p.returncode == 2 and not p.stdout, (args, req, p)
        assert json.loads(p.stderr)["error"] == error, (args, req, p.stderr)
        return
    assert not p.returncode, (args, req, p.stderr)
    return [json.loads(x) for x in p.stdout.splitlines()]


def eq(key, value):
    return dict(path=[key], eq=value)


exact = [eq("state", "SD"), eq("zone", "AG")]
ranges = [dict(path=["acres"], gte=5), dict(path=["value"], lt=200000)]
scopes = [dict(path=["history"], all=[dict(child=k, eq=v) for k, v in corn.items()])]
right = dict(exact=[eq(k, v) for k, v in line.items()])
words = dict(path=["owner"], query="river farm", edits="osa-v1",
             analyzer="unicode18-v1", max_expansions=4)
near = dict(relation="within", distance=dict(unit="ft", value=200))
touch = dict(relation="intersects")
cap = dict(center=[0, 0], radians=0.000001)


def ordinals(result):
    return [match["ordinal"] for match in result["matches"]]


def joins(left, selected, partners):
    requests = []
    expected = []
    for relation in [touch, near]:
        metres = 0 if relation == touch else 200 * 0.3048
        pairs = [(i, j) for i, x in selected.items() for j, y in partners.items()
                 if math.radians(abs(x - y)) * 6371000 <= metres]
        for drive in ["left", "right"]:
            for form, answer in [("pairs", pairs), ("left", sorted({i for i, j in pairs})),
                                 ("right", sorted({j for i, j in pairs}))]:
                requests.append(dict(relation, left=left, right=right, drive=drive, result=form))
                expected.append(answer)
    for req, answer, result in zip(requests, expected, db("join", req=requests), strict=True):
        assert result["total"] == len(answer)
        if req["result"] == "pairs":
            got = [(m["left"]["ordinal"], m["right"]["ordinal"]) for m in result["matches"]]
        else:
            got = ordinals(result)
        assert got == answer, (req, got, answer)
        assert len(result["left_exact"]) == len(result["left_ranges"]) == 2
        assert len(result["right_exact"]) == 3
        assert result["left_text"]["candidates"] == len(selected) + 1


def check(deleted):
    live = {i: f for i, f in enumerate(features, 1) if i not in deleted}
    parcels = {i: f for i, f in live.items() if "owner" in f[1]}
    selected = {i: x for i, (x, p) in parcels.items()
                if p["state"] == "SD" and p["zone"] == "AG"
                and p["acres"] >= 5 and p["value"] < 200000 and corn in p["history"]
                and p["owner"] in ("River Farm", "River Farms", "Rivers Farm")}
    partners = {i: x for i, (x, p) in live.items() if p == line}
    candidates = len(selected) + 1
    text = dict(words, max_candidates=candidates)
    counts = {"acres": sum(p["acres"] >= 5 for _, p in parcels.values()) + 1,
              "value": sum(p["value"] < 200000 for _, p in parcels.values())}
    legacy = eq("owner", "River Farms")
    a, b, c = db("verify", req=[legacy, dict(legacy, **cap), dict(exact=[legacy], **cap)])
    assert ordinals(a) == [i for i in (2, 3) if i not in deleted]
    assert ordinals(b) == ordinals(c) == ([] if deleted else [2])
    assert "segments" in b and "segments" not in c
    physical = {}
    for keys, bounds in itertools.product([exact, exact[::-1]], [ranges, ranges[::-1]]):
        plan = dict(exact=keys, ranges=bounds, exists=scopes, text=text)
        inside = [i for i, x in selected.items() if x == 0]
        window = dict(plan, **cap, text=dict(words, max_candidates=len(inside)+1))
        empty = dict(plan, exact=[*keys, eq("missing", False)])
        result, spatial, none = db("verify", req=[plan, window, empty])
        assert ordinals(result) == list(selected) and ordinals(spatial) == inside
        assert result["text"]["candidates"] == result["text"]["verified"] + 1 == candidates
        assert spatial["text"]["candidates"] == len(inside) + 1
        assert none["total"] == none["text"]["candidates"] == 0
        for row in [result, spatial, none]:
            assert row["text"]["expansions"] == 4
            assert row["exists"][0]["live_rows"] == len(parcels) - 1
            assert [r["live_rows"] for r in row["ranges"]] == [counts[r["path"][0]] for r in bounds]
        for leaf, stats in zip(keys, result["exact"], strict=True):
            assert physical.setdefault(leaf["path"][0], stats) == stats
        short = dict(plan, text=dict(words, max_candidates=candidates-1))
        db("query", req=short, error="text_candidates")
        db("query", req=dict(empty, text=dict(text, max_expansions=3)), error="text_expansions")
        db("join", req=dict(near, left=short, right=dict(exact=[eq("kind", "none")])),
           error="text_candidates")
        joins(plan, selected, partners)

    q = dict(exact=exact, ranges=ranges, exists=scopes)
    plain, limited, repeated = db("verify", req=[
        dict(q, **cap), dict(q, limit=0), dict(q, exact=exact*2, ranges=ranges*2)])
    assert plain["geometry_decodes"] > 0 and "geometry_decodes" not in plain["ranges"][0]
    assert limited["matches"] == [] and limited["total"] == repeated["total"]
    assert len(repeated["exact"]) == len(repeated["ranges"]) == 4
    assert repeated["geometry_decodes"] == 0
    for drive in ["left", "right"]:
        role = dict(exact=[eq("network", "north"), eq("number", "14")])
        relation = dict(near, distance=dict(unit="ft", value=600), drive=drive, left=role)
        a, b = db("join", req=[relation, dict(relation, right=role)])
        assert a["total"] == 3 and b["total"] == 6
        assert "right_exact" not in a and b["right_exact"] == b["left_exact"]


def arrays():
    small = dict(path=["acres"], lte=10)
    large = dict(path=["acres"], gte=5)
    three = eq("acres", 3)
    plans = [
        dict(exact=[three, eq("acres", 12)]),
        dict(exact=[three, eq("acres", "3")]),
        dict(exact=[eq("state", "ND"), eq("state", "SD")]),
        dict(three, ranges=[large, small]),
        dict(exact=[three], range=large),
        dict(three, range=dict(small, gte=5)),
        dict(exact=[eq("other", None)]),
        three,
        dict(three, **cap),
    ]
    got = db("verify", req=plans)
    assert list(map(ordinals, got)) == [[17]]*5 + [[], [18], [17, 18], [17, 18]]
    assert "range" in got[4] and "ranges" not in got[4]
    assert got[7]["geometry_decodes"] == 0 and "segments" in got[8]


def invalid():
    for bad, error in [
        (dict(exact=[]), "exact"), (dict(exact=exact[0]), "exact"),
        (dict(ranges=[]), "ranges"), (dict(ranges=ranges[0]), "ranges"),
        (dict(exact=exact, **exact[0]), "exact"), (dict(exact=exact, eq="SD"), "exact"),
        (dict(ranges=ranges, range=ranges[0]), "ranges"),
        (dict(exact=[None]), "exact_members"),
        (dict(exact=[dict(exact[0], extra=1)]), "exact_members"),
        (dict(exact=[eq("state", [])]), "expected_scalar"),
        (dict(exact=[dict(path=["history", "crop"], eq="corn")]), "group_scope"),
        (dict(ranges=[dict(path=["state"], gt=0)]), "range_path"),
        (dict(ranges=[dict(ranges[0], extra=1)]), "range_members"),
        (dict(ranges=[dict(ranges[0], lt=1)]), "range_inverted"),
        (b'{"exact":[{"path":["x"],"eq":true,"eq":false}]}', "duplicate_key"),
    ]:
        db("query", req=bad, error=error)
    left = dict(exact=exact, text=dict(words, max_candidates=1))
    for bad in [dict(right, **cap), dict(right, limit=1)]:
        db("join", req=dict(touch, left=left, right=bad), error="condition")
    db("join", req=dict(touch, left=left, right=dict(ranges=[dict(ranges[0], lt=1)])),
       error="range_inverted")


def gaps():
    # Both lists contain 100 rows. The first ends where the second
    # starts. Keep that entry until the last driver row reaches it.
    with (root / "gap").open("wb") as stream:
        for i in range(199):
            f = dict(type="Feature", properties=dict(a=i <= 99, b=i >= 99),
                     geometry=dict(type="Point", coordinates=[0, 0]))
            stream.write(b'\x1e' + json.dumps(f).encode() + b'\n')
    db("add", root / "gap", "two")
    keys = [eq("a", True), eq("b", True)]
    first, second = db("verify", req=[dict(exact=keys), dict(exact=keys[::-1])])
    assert ordinals(first) == ordinals(second) == [100]
    assert first["exact"] == second["exact"][::-1] == [
        dict(postings=100, reads=100, drives=1), dict(postings=100, reads=1, drives=0)]


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "fields"
    config = root / "config.json"
    config.write_text(json.dumps(settings))
    subprocess.run([exe, "init", directory, config], check=True, stdout=subprocess.DEVNULL)
    with (root / "input").open("wb") as stream:
        for x, props in features:
            f = dict(type="Feature", id="same", properties=props,
                     geometry=dict(type="Point", coordinates=[x, 0]))
            stream.write(b'\x1e' + json.dumps(f).encode() + b'\n')
    receipt, = db("add", root / "input", "one", 1)
    assert receipt["rejected"] == 0
    invalid()
    for step in ["split", "merged", "masked", "compacted"]:
        if step == "masked":
            db("delete", req=[2])
        if step in ["merged", "compacted"]:
            db("merge")
        check({2} if step in ["masked", "compacted"] else set())
        arrays()
    directory = root / "gaps"
    subprocess.run([exe, "init", directory], check=True, stdout=subprocess.DEVNULL)
    gaps()
    print("document conjunction, candidate counts, joins and legacy selectors passed")

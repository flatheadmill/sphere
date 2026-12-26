# Sphere

Sphere builds a read-only geographic index from a GeoJSON Text Sequence.
Its coordinates describe a unit sphere. A search intersects a closed spherical
cap with the indexed features and can require equality at a property path.

## Build

Use Blood 0.0.23. The Python integration test uses only the standard library.

```sh
blood load .
blood test
blood check
blood lint
blood build --release -o sphere
python3 tests/segment.py ./sphere
```

## Use

```sh
./sphere check input.geojsonseq
./sphere ingest input.geojsonseq data.sphere 2> rejected.jsonl
./sphere inspect data.sphere
./sphere audit data.sphere
./sphere dump data.sphere > admitted.geojsonseq
echo '{"center":[-102.55,43.03],"radians":0.001,"path":["place"],"eq":"town"}' |
    ./sphere query data.sphere
```

Frame each feature with a record separator byte (30) and a final line feed.
Newlines inside the JSON are allowed. Check and ingest report rejected records
on standard error with a one-based input ordinal and a reason. Both commands
continue at the next separator. Ingest publishes a segment containing only
the admitted features. Check the counts before using it.

The query reads an object or array of objects from standard input. The center
is longitude and latitude in degrees. The radius is in radians, greater than
zero and no greater than pi. Omit both `path` and `eq` for a spatial search
alone. Each path component is a literal object key relative to `properties`.
A scalar matches any equal value along that path through arrays. Strings,
numbers, booleans and null are distinct. Numbers compare as decimals, without
rounding integers to double precision. Nonzero numbers with explicit exponent
magnitude over one billion are unsupported.

Each response line gives input ordinals in source order, the exact total
before limiting, the spatial candidate count, the count after property
filtering, the number of vertices decoded and the search time in nanoseconds.
Set `limit` to change the default of 100 returned ordinals. The feature's
optional `id` need not be unique. Dump reconstructs each admitted feature,
including its properties, identifier and foreign feature members.

## Geometry

A feature must have object or null properties and a Point, LineString or
MultiPolygon geometry. The geometry object has just `type` and `coordinates`.
Use two finite numbers per position in the ranges [-180,180] and [-90,90].
The shorter great circle arc joins consecutive positions. A cap wholly inside
a polygon matches even when it touches no edge. A hole excludes its interior
but includes its boundary.

This version admits regional features. All vertices must be within 60 degrees
of the first, and their component along the first vertex's dominant signed
cube axis must be at least 0.25. This permits a common gnomonic chart. Shells
run counterclockwise in that chart and holes clockwise. Close every ring
explicitly. Zero length edges, self-intersections, contacts between rings,
misplaced holes and overlapping members are rejected. The restriction on
isolated contacts excludes some otherwise valid polygons. No repair is
attempted.

## Storage and checks

Ingest accepts two optional arguments after the output path:

* `e7` stores signed ten-millionths of a degree if division restores every
  coordinate in the feature exactly. Otherwise it stores binary64 pairs.
  `plain` always stores the pairs. `xyz` also stores projected vectors.
* `anchor` posts a feature at its first vertex in an S2 cell chosen by the
  feature's reach. `ancestor` posts at the common ancestor of the vertices,
  or all six roots if the vertices occupy different faces.

The defaults are `e7` and `anchor`. The writer holds the sections in memory.
The reader maps an immutable file and checks its header, section bounds and
column endpoints on open. It checks individual slices on access. Audit checks
section checksums, geometry, index order and expected cell and property
assignments. Audit
a new segment before relying on it. Do not modify a mapped file in place.

Use `verify` in place of `query` to check the spatial candidate set, property
postings and combined result against a full scan for every request. This
checks traversal and indexing. It shares the geometry predicates with query.

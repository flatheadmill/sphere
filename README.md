# Sphere

Sphere indexes GeoJSON Text Sequences in immutable geographic segments.
Its coordinates describe a unit sphere. A search intersects a closed spherical
cap with the indexed features and can require equality at a property path.
A directory can also search by a supplied geometry and index words,
numeric ranges and observations within a feature. A join finds features in
the same directory that intersect or lie within a given distance of each other.

## Build

Use Blood 0.0.23. The Python integration tests use only the standard library.

```sh
blood load .
blood test
blood check
blood lint
blood build --release -o sphere
python3 tests/segment.py ./sphere
python3 tests/balls.py ./sphere
python3 tests/lifecycle.py ./sphere
python3 tests/composition.py ./sphere
python3 tests/join.py ./sphere
python3 tests/lexical.py ./sphere
python3 tests/proximity.py ./sphere
python3 tests/numeric.py ./sphere
python3 tests/groups.py ./sphere
python3 tests/domain_edges.py ./sphere
python3 tests/conjunction.py ./sphere
python3 tests/literal.py ./sphere
python3 tests/features.py ./sphere
python3 tests/recovery.py blood
python3 tests/domain_recovery.py blood
```

## Single segments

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

## Directories

Use a directory to add features over time. Each add writes immutable segments
and publishes the whole set at once. Use a new directory name for `init`.

```sh
./sphere init places
./sphere db places add input.geojsonseq import1 50000 67108864
./sphere db places inspect
echo '{"center":[-102.55,43.03],"radians":0.001,"limit":10}' |
    ./sphere db places query
./sphere db places audit
```

Keep the input file unchanged until the add finishes. The last two arguments
are optional. They limit the number of input records and input bytes in each
batch. The example gives the defaults. Both counts include rejected records.
A single record larger than the byte limit is rejected without parsing it.
The limits bound batches, not total process memory. The writer maps the
source file and builds one batch at a time.

**On any add failure, retry with the same token, input and limits.**
An interrupted add resumes from the last completed batch. A failure can
also occur after publication. Retrying a published add returns its original
JSON receipt and replays any rejection lines on standard error. The token
names a published add for the life of the directory. A new token requests
another copy, even when the bytes are identical.

Query, join and delete requests on standard input are limited to 16 MiB.
Except for [nearest](#domain-columns-and-exact-vector-search), a directory
query returns `matches` in source order and the exact `total`.
A cap by itself or with just `path` and `eq` reports per-segment counts.
With the `exact` list form it reports counts for the list instead.
The limit applies to the entire result. Each match gives its one-based
input `ordinal`, a `segment` key, a zero-based local `row` and the feature's
`id` if present. Ordinals continue across adds and
count rejections. They do not change when rows are deleted or segments are
merged. A feature identifier need not be unique.

Directory searches run serially by default. To let a query or verification
search several segments at a time, give the maximum number of workers:

```sh
./sphere db places query workers 4
./sphere db places verify workers 2
```

The limit includes the calling thread. The reader can use fewer workers
for small directories or when the runtime provides fewer threads. A single
segment always runs serially. Text searches also run serially because
their word and candidate limits apply across segments. Joins do not take
a worker count.

Requests in an array run one at a time. Each process has its own budget.
When running several processes, divide the available threads among them.
Each active search needs its own working memory. A parallel cap query
also keeps one result bit per physical row until the workers finish.

The reader counts every match before applying the output limit in
directory order. It reports the same search error it would have found
in that order. Times summed across segments measure work, not elapsed
time when searches overlap.

To get the complete GeoJSON Feature with each match, set `features` to
true in a directory `query` or `verify` request.

```sh
echo '{"path":["amenity"],"eq":"school","features":true,"limit":2}' |
    ./sphere db places query
```

The match keeps its address, ordinal and optional identifier and adds
a `feature` member. Its value is the same Feature as in a live dump of
that generation. The reader omits line breaks between JSON tokens to
keep each response on one line. Escaped characters in strings are
unchanged. Set `features` to false or omit it for the usual response.

The limit counts matches, not bytes. Selection counts exclude the work
of reconstructing Features for output. The program writes large responses
in parts. Check the exit status. An error can leave an incomplete line.

```sh
echo '[1]' | ./sphere db places delete
./sphere db places dump > live.geojsonseq
./sphere db places dump physical > physical.geojsonseq
./sphere db places merge
./sphere db places gc
./sphere db places gc apply
```

Delete accepts a JSON array of ordinals or addresses such as
`{"segment":2,"row":0}`. A retired segment or an out-of-range address fails
the whole request. An ordinal already deleted, rejected or removed by a merge
has no effect. The count is the number newly deleted. Query, verify and dump
skip deleted rows. A physical dump includes them until merge removes them.
Audit checks all physical rows and reports both physical and live counts.
The optional `physical` argument does not change these checks or counts.

Merge takes all segments by default. To merge a run, supply the consecutive
segment keys in inventory order after `merge`. It copies surviving native
columns and merges the sorted postings in memory. Allow room for the new
segment and for the old files on disk. Use smaller runs to limit memory.
The old addresses expire when their segment is replaced. Collection lists
unreferenced files by key. Only `gc apply` removes them.

### Directory declarations

Every directory supports angular distances. To use lengths as well,
declare the radius of the sphere in metres when creating the directory.
There is no default radius. For example:

```sh
cat > settings.json <<'EOF'
{
  "distance": {"radius_metres": 6371000},
  "numeric": {"paths":[["population"],["measurements","height"]]},
  "text": {"analyzer":"unicode18-v1","policy":"osa-v1","paths":[["name"]]}
}
EOF
./sphere init regions settings.json
./sphere db regions add input.geojsonseq import1
```

Supply one or more members, or omit the file altogether. The radius
must be positive and finite.
It assigns a scale to the unit sphere, not an ellipsoid. The directory
and each segment retain the declaration. Changing it requires a rebuild.
The original text declaration without an enclosing `text` member is
also accepted.

### Combining conditions

Use `exact` and `ranges` in a directory query or on either side of a
spatial join. Every condition must hold on the same feature. For example,
find towns in South Dakota with at least 1,000 inhabitants and a recorded
height below 500:

```sh
./sphere db regions query <<'EOF'
{
  "exact": [
    {"path": ["place"], "eq": "town"},
    {"path": ["addr:state"], "eq": "SD"}
  ],
  "ranges": [
    {"path": ["population"], "gte": 1000},
    {"path": ["measurements", "height"], "lt": 500}
  ]
}
EOF
```

Omit either list when not needed. A supplied list must have at least
one item. For a single equality use `path` and `eq` instead of `exact`
if you prefer. A single `range` can replace `ranges`. Do not use both
forms of the same condition in one selector. Equality needs no numeric
declaration or cap. Values keep their JSON types. A null matches an
explicit null, not a missing property.

The search starts with the shortest equality list in each segment.
An absent key supplies an empty list. The response reports one item
per condition in `exact`, in request order, including repetitions.
Each item gives the total length of its lists (`postings`), the number
of entries read (`reads`, including repeated reads) and how often
the search started with this condition (`drives`). Join responses use
`left_exact` and `right_exact`. These counts describe work on the
stored lists, including deleted rows. They can change after a merge.

### Numeric ranges

Use `range` in a directory query or on either side of a join. For example,
find towns with a recorded population from 1,000 through 5,000:

```sh
./sphere db regions query <<'EOF'
{
  "path": ["place"], "eq": "town",
  "range": {"path": ["population"], "gte": 1000, "lte": 5000}
}
EOF
```

Each range names a declared numeric path. Give a lower bound (`gt` or
`gte`), an upper bound (`lt` or `lte`), or both. The forms ending in
`e` include equality. A lower bound greater than the upper bound is an
error. Equal bounds with either end open give an empty result.

Use JSON numbers, not strings. A number at a declared path has one
posting list for both equality and range selection. Both use the
decimal digits as written, so `3.308e3` equals `3308`, and
`9007199254740992` and `9007199254740993` are distinct. For numbers at
these paths and their query bounds, the explicit exponent must have
magnitude at most one billion, even for zero. Missing properties,
strings such as `"3308"`, booleans and null do not match a range.

Arrays do not advance the path. A single value must meet both bounds.
For example, `[5,20,20]` does not match the interval from 10 through
15. It matches the interval from 5 through 20 once. Separate conditions
apply to the row, so the same array can satisfy both `eq: 5` and a
range above 10. Likewise, two separate ranges, one with `gte: 10` and
the other with `lte: 15`, match this array. To require one number
between 10 and 15, put both bounds in one range.

The response reports `ranges`, or `left_ranges` and `right_ranges` in a
join. A single `range` instead gives one object under `range`,
`left_range` or `right_range`. For each interval the counts `values`
and `postings` measure the physical lists and entries visited, including
deleted entries and repeated values in different segments. The `live_rows` count is distinct within the
range before the other conditions. The time `ns` covers the range
lookups and forming that set. A range alone needs no geometry reads.
With a cap, `geometry_decodes` counts features examined for the cap.
This count appears under `text` for a text query, otherwise under
`range` for the single form or at the top level for a list.
Use `verify` to compare selection with a scan of the stored features.

### Repeated objects

Suppose a feature records the following observations:

```json
{"history":[{"year":2020,"crop":"wheat"},{"year":2021,"crop":"corn"}]}
```

The feature mentions 2020 and corn, but it does not report corn in
2020. To test several conditions on one object, declare the array as
a group when creating the directory:

```sh
cat > groups.json <<'EOF'
{
  "groups": [
    {"path":["history"], "children":[
      {"name":"year", "kind":"number"},
      {"name":"crop", "kind":"string"}
    ]}
  ]
}
EOF
./sphere init fields groups.json
./sphere db fields add input.geojsonseq import1
```

Use `exists` in a directory query or on either side of a join. Each
item in the list tests one object. This query excludes the feature
above:

```sh
./sphere db fields query <<'EOF'
{
  "exists": [
    {"path":["history"], "all":[
      {"child":"year", "gte":2020, "lt":2021},
      {"child":"crop", "eq":"corn"}
    ]}
  ]
}
EOF
```

Separate items can match different objects. This request includes
the feature:

```json
{"exists":[
  {"path":["history"], "all":[{"child":"year","eq":2020}]},
  {"path":["history"], "all":[{"child":"crop","eq":"corn"}]}
]}
```

Every item must match. Use a nonempty `all` list, or `"any":true`
instead of `all` to ask whether there is at least one object. An empty
object counts. A missing array or an empty array supplies no objects.
One or more matches select the feature once.

Group paths start at `properties`. They pass through objects only.
Do not declare a group at, below or above another group or a text or
numeric path. Ordinary equality cannot address a group or its children.
Child names are literal and unique within a group. Strings match
exactly. Numbers use the same equality and interval rules as numeric
paths. A child may be missing. A null, array or other value of the
wrong type in a declared child rejects the feature. Omit an absent
group rather than writing null. Undeclared children are retained but
not indexed.

The response gives one set of counts per item in `exists`, or in
`left_exists` and `right_exists` for a join. The `lists` and `entries`
counts include the lengths of posting lists found, even when the
search skips over some entries. The `observations` count includes all
matching objects and `parents` counts their distinct features before
deletion. Only `live_rows` excludes deleted features. These counts
precede the other conditions on the feature. The time `ns` includes
selection and projection to features. With just group conditions and a
cap the response reports `geometry_decodes` at the top level.

Each group can have at most 4,294,967,295 observations and as many
distinct terms per segment. An add can start a new batch before a
feature would exceed the observation limit. A merge over either limit
fails without replacing the old segments.

### Domain columns and exact vector search

Opt in at `init` with a `columns` declaration. For example:

```sh
cat > columns.json <<'EOF'
{
  "columns": {"budget":67108864, "roots":[
    {"path":["kind"], "kind":"string"},
    {"path":["size"], "kind":"number"},
    {"path":["embedding"], "kind":"vector", "dimension":2}
  ]},
  "numeric": {"paths":[["size"]]},
  "groups": [{"path":["history"], "children":[
    {"name":"crop", "kind":"string"}, {"name":"year", "kind":"number"}
  ]}]
}
EOF
./sphere init parcels columns.json
./sphere db parcels add input.geojsonseq import1
./sphere db parcels query <<'EOF'
{
  "nearest":{"path":["embedding"], "vector":[3,4], "k":10},
  "where":{"range":{"path":["size"],"gt":0},
           "exists":[{"path":["history"],"all":[{"child":"crop","eq":"corn"}]}]}
}
EOF
```

This format (`SPHERE16`) gives each root field one optional slot per feature.
Paths pass through objects only. Omission is distinct from zero or an empty
string. Explicit null, a wrong type or a repeated scalar rejects the feature.
Declare each root number in `numeric.paths` too. Other numeric paths retain
ordinary array membership. At most one group and one vector are supported;
the group children share one row per object, including `{}`. Root paths may
not overlap one another or the group. The vector is a single value, not a
group or a list of scalar equality terms. Keep its path disjoint from
text and numeric paths.

`nearest` requires a vector path, a query vector and a nonnegative integer
`k`. Omit `where` for all live features, or supply the same conditions as
one side of a join, without output options. Only live matches with a vector
enter the ranking. The response has `generation` and up to `k` `matches`,
each with `distance`, `ordinal`, `segment` and `row`. Order is ascending
squared Euclidean distance, then source ordinal, across the whole directory.
There is no normalization or graph. Stored and query vectors must match
the declared dimension (1 to 65,536). Sphere rounds JSON numbers directly
to finite binary32, nearest with ties to even. It widens both operands
to binary64 before subtraction and accumulates in coordinate order with
separate rounding for subtraction, squaring and addition.

`columns.budget` sets a local ingestion limit at `init` or `compose`.
Inspection reports it as `column_budget` separately from the logical fields.
Each add records the effective limit in its checkpoint and receipt. The
limit applies to a deterministic batch charge, not to RSS, input,
dictionaries or merge. Reserve 2,048 bytes plus 1,024 per
root or child field. Charge 64 per feature, another 24 if grouped, 64 per
observation, and `64 + 6 * (9 + value_bytes)` per scalar slot. Use zero
value bytes for omission, decoded UTF-8 length for strings and the raw
number literal length **plus 10** for decimals. Each vector slot costs
`6 * (1 + 4 * dimension)`, even when missing. Init rejects a budget below
the fixed charge. A feature too large for a fresh batch gets `column_budget`;
one that fits only a fresh batch starts it at the same source ordinal.

Rebuild experimental `SPHERE16` directories that stored the budget in the
segment declaration. That pre-release format is not accepted. Earlier
`SPHERE11` through `SPHERE15` directories are unaffected.

Opening a reader validates the mapped columns once per invocation. Even
ordinary directory selectors currently scan declared scalar and child
columns and compare live matches against postings before text or spatial
filtering. Posting counters do not include this extra work. This checks
agreement, not a speedup. `verify` also checks predicate membership against
stored features; it uses the same vector ranking as `query`. Audit compares
column slots, including vector bits and deleted rows, with the stored
Feature envelopes. Those envelopes still supply reconstructed properties.

### Text membership

To index words, give `init` a JSON file listing the property paths to
analyze. Other property paths still support ordinary equality.

```sh
echo '{"analyzer":"unicode18-v1","policy":"osa-v1","paths":[["name"],["label"]]}' > text.json
./sphere init names text.json
./sphere db names add input.geojsonseq import1
./sphere db names query <<'EOF'
{
  "path": ["leisure"], "eq": "park",
  "text": {
    "path": ["name"], "query": "Riversdie Park",
    "analyzer": "unicode18-v1", "edits": "osa-v1",
    "max_expansions": 100, "max_candidates": 50
  }
}
EOF
```

The spelling in the query is intentional. Swapping adjacent letters
costs one edit. Use `edits: "exact"` to require equal analyzed words.
Both modes require every query word in **one stored string**. Word order
does not matter, extra words are allowed and a word can be used more
than once. Thus `park park` finds `Park`, but `river park` does not find
the array `["River","Park"]`. There is no prefix matching or ranking.
Use an ordinary `path` and `eq` for equality of the whole original value.

The analyzer takes maximal runs of Unicode 18 alphanumeric characters
and applies simple case folding. It does not normalize, remove accents
or divide a run into words by language. For example, a combining acute
accent separates runs while a precomposed accented letter does not.
Each run must fit 255 UTF-8 bytes both before and after folding. A longer
run rejects the feature or query. Non-string values are ignored by the
text index. Empty stored strings contribute no words. A query must have
one to 32 words, counting repetitions.

The `osa-v1` rule allows no edits for query words of one or two Unicode
scalars, one for three to five, and two for six or more. Count insertions,
deletions, substitutions and adjacent swaps by optimal string alignment.
The length is that of the folded query word, not the stored word.

Use `text` alone or with exact conditions, numeric ranges and groups.
A directory query may also include a spherical cap or an intersection test.
For each text condition, supply two positive limits:

* `max_expansions` counts distinct matching dictionary words with a live
  posting on the path, across all segments and query words.
* `max_candidates` counts live rows that pass the posting conjunction,
  all exact conditions, numeric ranges, group tests and the spatial test
  before checking strings. A join partner does not reduce this count.

Exceeding either limit fails the request, even if the output limit is
zero. A bound of 50 candidates can be exceeded even when no stored string
matches all the words. Two optional physical limits are `max_scans`
(default 2,000,000) and `max_postings` (default 20,000,000). A scan is
one dictionary entry examined on the path, or one word lookup per segment
when no query word allows an edit. Physical limits count repeated work
across segments and include deleted postings. Merging can reduce that work.

The response reports these counts under `text`, or `left_text` and
`right_text` for the supplied join sides. It also reports strings tested,
token comparisons, geometry decodes, verified rows and separate
times in nanoseconds for selection and verification. The `verify` command
checks a text query against a direct scan of stored properties and geometry.

### Intersection with a supplied geometry

Use `intersects` in a directory `query` or `verify` request. For example,
find public schools that touch or lie inside a boundary:

```sh
./sphere db places query <<'EOF'
{
  "exact": [
    {"path": ["amenity"], "eq": "school"},
    {"path": ["operator:type"], "eq": "public"}
  ],
  "intersects": {
    "type": "MultiPolygon",
    "coordinates": [[[[-103.32, 44.03], [-103.19, 44.03], [-103.19, 44.08],
                      [-103.25, 44.08], [-103.25, 44.11], [-103.32, 44.11],
                      [-103.32, 44.03]]]]
  }
}
EOF
```

Supply a Point, LineString or MultiPolygon, not a Feature. The same
[geometry rules](#geometry) apply as on input. For a single polygon,
close the rings and put its coordinates in a one-element array. The
search prepares the geometry once and never stores it. A stored copy
of the same geometry matches. Touching at a single point counts.

Use the intersection test alone or with property or text conditions.
It takes the place of the cap, so omit both `center` and `radians`.
It can also select either side of a directory join. It is not available
in single segment queries.

The search can read a small set of selected geometries directly.
Otherwise it searches the anchor index and tests the row number in
each posting against the selection. A segment with no rows left after
the other conditions needs neither search. Without other conditions
the search always uses the index.

The `intersects` counts describe the work before the output limit:

* `direct_segments`, `direct_rows` and `direct_bytes` count segments,
  rows and encoded geometry bytes read directly.
* `ranges` and `range_postings` count the cell ranges found and the
  postings they cover. A long list can make a direct search cheaper
  even after finding the ranges.
* `cell_segments` counts segments searched through the postings.
  `candidates` counts postings visited, `live_candidates` excludes
  deletions and `eligible` counts those that pass the other conditions,
  including word postings.
* `geometry_decodes` is the sum of `direct_rows` and `eligible`.
  `cap_rejects` and `box_rejects` count pairs ruled out by bounds.
  `comparisons` counts the remaining pairs and `edge_pairs` counts
  pairs of arcs tested.

With text, `intersects.matches` equals `text.candidates`. Checking that
the words occur in one string can still reduce the final `total`.
The decode counts under `text` and `intersects` describe the same work.
The single `range` count `geometry_decodes` is for caps and stays zero.
The extra work of `verify` is not included. It compares the supplied
geometry directly with every live geometry, even those that fail other
conditions.

### Distance from a supplied geometry

Use `within` to find Features at most a given distance from a Point,
LineString or MultiPolygon. For example, to find everything within
200 feet of a path in a directory with a declared radius:

```json
{
  "within": {
    "geometry": {
      "type": "LineString",
      "coordinates": [[-103.25, 44.08], [-103.24, 44.07]]
    },
    "distance": {"value": 200, "unit": "ft"}
  }
}
```

One point of the Feature is enough. A road need not stay within
200 feet for its entire length. Intersection and containment count
at distance zero. The [join distance rules](#spatial-joins) apply.
Use this condition in place of a cap or `intersects`, alone or with
the same property and text conditions. A join may use it on either
side, independently of the relation between the two sides.

The search can accept a range of anchors before reading any geometry.
To reject the range it allows for the full reach of the Features.
For the remaining rows it compares trees of edge runs and reads
individual vertices as needed. The `verify` command also compares
the complete geometries without either tree.

The `within` counts report work before the output limit. The `bulk` and
`rejected` counts cover whole posting ranges before property and deletion
filters. The `rim` count covers the individual live rows tested, including
`direct` rows from small selections. Of these, `root_hits` and
`root_rejects` need only the stored bounding ball. The rest open
geometry `headers`. The `vertices` count includes repeated reads.
With text, the candidate limit applies after the distance test and
before checking the original strings.

### Spatial joins

Find pairs of schools and school buildings that intersect. Touching at
a single point counts. Both sides read the same generation of the directory.

```sh
./sphere db places join <<'EOF'
{
  "relation": "intersects",
  "left":  {"path": ["amenity"], "eq": "school"},
  "right": {"path": ["building"], "eq": "school"},
  "drive": "right",
  "result": "pairs",
  "limit": 10
}
EOF
```

To find parks no more than 200 feet from a river, use a directory with
a declared radius. A park on the river counts.

```sh
./sphere db regions join <<'EOF'
{
  "relation": "within",
  "distance": {"value": 200, "unit": "ft"},
  "left":  {"path": ["leisure"], "eq": "park"},
  "right": {"path": ["waterway"], "eq": "river"}
}
EOF
```

`within` measures the shortest separation of the two closed geometries,
including the interiors of arcs and the boundaries of holes. A distance
of zero gives the same pairs as `intersects`. An angle of pi or more
includes every eligible pair. Only `within` takes a `distance`.

Use a finite nonnegative value in radians (`rad`) or degrees (`deg`).
With a declared radius, metres (`m`), kilometres (`km`) and international
feet (`ft`) are also available. Even zero in these units requires a
radius. Degrees are multiplied by pi/180. Kilometres are multiplied
by 1000 and feet by 0.3048 before dividing metres by the radius.
Conversion must not overflow or turn a positive length or angle into zero.

Equality counts. The comparison uses the computed binary64 angle and
the converted threshold in radians, without a tolerance. A separation
computed from projected coordinates may differ in the last bits from
the angle suggested by the input degrees.

Supply an object or an array of objects. Each request needs `relation` and
`left`. Each side accepts exact conditions, text, numeric ranges,
group tests and either `intersects` or `within`. Neither side takes a
cap, a limit or a request for Features. The join applies its limit to
the output, not the inputs.
A row never matches itself. Distinct rows may have the same `id`.

For example, find roads through a supplied point that meet a park.
The road may meet the park anywhere along its length. The park need
not contain the point.

```sh
./sphere db places join <<'EOF'
{
  "relation": "intersects",
  "left": {
    "path": ["kind"], "eq": "road",
    "intersects": {"type": "Point", "coordinates": [-103.25, 44.08]}
  },
  "right": {"path": ["kind"], "eq": "park"}
}
EOF
```

The supplied geometry selects complete features before the text
candidate limit on that side applies. A `within` distance applies only
to the stored pair. It does not enlarge either selection. The response
reports the work of each supplied geometry under `left_intersects` or
`right_intersects`, or under `left_within` or `right_within` for distance.
A self join selects once and reports only the left
selection.

* With both conditions, each pair has a `left` and a `right` match in the
  requested roles. If both rows satisfy both conditions, both orders count.
* Omit `right` to join a set to itself. Each pair appears once, with the
  lower ordinal first. For example, this lists roads that meet another road
  of the same class:

```sh
echo '{"relation":"intersects","left":{"path":["highway"],"eq":"residential"},"result":"left"}' |
    ./sphere db places join
```

The default `result` is `pairs`, sorted by left ordinal then right ordinal.
Choose `left` or `right` for distinct rows on that side, in ordinal order.
When `right` is omitted, either choice returns every row with a partner,
including rows that only appear second in a pair. The default `limit` is
100. Set it to zero for the exact `total` without the list.

To include Features, name the sides in a nonempty `features` list on
the join itself. For example, add `"features": ["left"]` to the school
join above. Each pair then includes the school under `left.feature`.
A school with three matching buildings appears three times. To get
each school once, also set `"result": "left"`.

For pairs, including pairs from a self join, ask for `["left"]`,
`["right"]` or both in either order. For distinct rows name only
the side you return, even on a self join where the two sets are the
same. Do not repeat a side. Omit the list for the usual response.

The driving side searches the cell index on the other side once per driving
feature. Set `drive` to `left` (the default) or `right` to compare costs.
This does not change the roles or order of the results.
For distinct driving rows in a two-sided join, the next driver starts
with the last probe segment that supplied a witness and wraps around
if necessary. Pair output and self joins keep their original order.

Each response includes `stats`. The initial scan of probe postings is
counted in `scanned_postings`. For sparse selections the search can use a
smaller list of `copied_postings`. The traversal skips unoccupied ranges
(`pruned_postings`) before testing their distance. The postings it visits
are `candidates`, then `live_candidates` after deletions, then `eligible`
after property filtering. These counts include repeated visits.

Joins with at least 16 drivers and 128 probes remember up to 4,093
cell splits for the duration of a request. Each entry belongs to one
segment's probe list. Only the four split offsets are reused; each
driver makes its own distance test. In `stats.cuts`, `hits` counts reused
splits, `misses` counts computed splits with the cache enabled and
`replacements` counts misses that displaced a different entry.

The search can reject a pair before a geometry cache lookup (`bounds_hits`).
It reads the root ball before decoding the geometry, even at distance
zero. For intersection it replaces the saved ball with the probe's box
after decoding. For positive distances it keeps the ball instead.
Points have no stored ball, so their first visit needs a decode.
`header_rejects` counts the subset of `bounds_hits` settled by a freshly
read root rather than a saved bound. Consequently `probe_decodes` can
be smaller than `distinct_probes` even when some probes are decoded again.

After lookup, pairs that pass the anchor cap and box tests count toward
`comparisons`. The root balls can still exclude a pair (`root_rejects`).
To compare edges, the search descends both stored trees, splitting the
side with more edges first. Each pass counts the stored node pairs
visited (`ball_pairs`), the pairs set aside as too far apart
(`ball_rejects`) and the surviving pairs of runs (`leaf_pairs`).
These are counts of work, not distinct feature pairs.

Within a surviving pair the join halves the longer edge span until
each side has at most four edges. It can skip a pair of spans if their
balls are farther apart than the distance for this pass: zero for
crossings, the requested distance for vertices and arc interiors.
The join remembers up to 4,093 subspan balls per request, shared by
both sides and all passes. It reuses a ball only for the same segment,
row and edge interval. This does not change the trees on disk.

In `stats.refinement`, `fits` counts balls computed, `hits` counts
balls reused and `replacements` counts fits that displaced another
ball. Each fit or hit leads to a separation test. The pairs of spans
ruled out count toward `rejects`. Their `skipped_edge_pairs`,
`skipped_vertex_pairs` and `skipped_vertex_arcs` count the individual
tests covered by those rejections, not work left after finding a match.
Each edge owns its start vertex. The last edge of a line also owns its
end vertex. A point contributes one vertex and no edges.

The absence of an edge crossing does not rule out containment. The
search still tests a point from each component against the other area.
For distance it checks the vertices before looking for perpendiculars.
`edge_pairs` counts arc pairs tested for intersection. Of the `vertex_pairs`
and `vertex_arcs` visited for distance, chord bounds leave `point_angles`
to measure and `wedge_tests` to locate perpendicular feet. Only feet inside
the arc require measuring `interior_angles`.

`left_ns` and `right_ns` time the two selections. Preparing a supplied
geometry happens earlier and has its own `prepare_ns`. `probe_setup_ns`
times the scan that prepares the probe postings. `traversal_ns` times the
search from the driving rows, including collecting matches. Within that
search, `ranges_ns` times cell traversal, `intersection_ns` the intersection
predicate and `distance_ns` the additional distance work. The intersection
time includes `containment_ns` for point and component tests. The
`decode_ns` timer counts decoding and preparing the driving and probe
geometries during traversal.
The `matches` counter in `stats` counts successful tests, not distinct rows.
Row searches may stop testing a row once it has a partner. Use `total` for
the size of the requested result. The time `ns` includes selection, search
and result collection but not opening the directory, final sorting or output.

#### Accounting for join traversal

`stats.probe_segments` counts segments with at least one selected probe.
`stats.traversal.searches` counts actual visits to those segments by
drivers. Each visit searches a list of anchor postings, using the smaller
copied list when present. `cells` counts synthetic cell visits, including
empty intervals and the six face roots per search.

The following four counts sum to `stats.traversal.postings`, counting the
list again at each search:

* `pruned_postings`: intervals with no eligible posting. This is also the
  original `stats.pruned_postings`.
* `geographic_postings`: intervals excluded by the cell distance bound.
* `terminal_postings`: spans emitted at a leaf, a small interval, a broad
  search or a cell wholly inside the cap.
* `resident_postings`: spans at an internal cell itself, not its children.

The last two are candidate spans, **not** accepted matches. Their combined
length is `stats.candidates` plus two counts of unread postings. When a
join of two selections asks for distinct driving rows, the first witness
can leave the tail of its span (`unread_span_postings`) and subsequent
spans in that search (`unread_later_postings`) unread. Later nonempty probe
segments (`skipped_probe_segments`) have no spans yet. In this case
`witness_comparisons` sums the number of comparisons through the first
witness over successful drivers only. These four counters are zero for
pair output, self joins and distinct probe output.

Set `"segment_stats": true` in a join request for a `segments` array in
inventory order. Each entry gives the segment key, selected probe rows,
traversal counts, candidates visited and comparisons made. A segment with
selected probes can have zero searches.

### Resuming an add

To see progress while the writer is running:

```sh
./sphere db places status
```

The response gives the published generation and an `active` object, or
null if no add is pending. The object gives the token, batch limits,
input length in bytes, byte offset of the next record, records processed,
rejections and segment count. Progress includes only completed batches.
Until the initial input checksum finishes there is no checkpoint for a new
add. The first checkpoint has offset zero. The final offset can equal the
input length before publication. Status does not wait for the writer lock.

Run the original command again to resume:

```sh
./sphere db places add input.geojsonseq import1 50000 67108864
```

A new add checksums the whole input in 4 MiB blocks before building
segments from the mapped file. A retry also reads the whole input,
including the unprocessed suffix. It checks
the record boundaries and checksum of the completed prefix without
indexing it again. It checks the staged segments as on an ordinary open,
verifies the rejection log through the saved length and discards any
uncommitted log tail. Keep the file unchanged and use the same version
of the program throughout the add.

An unfinished add prevents another add, deletion or merge. Readers,
including `inspect` and `audit`, see only the published inventory. Collection
keeps files named by the checkpoint. If the source is lost or you want to
discard the unfinished work, stop the writer and use its token:

```sh
./sphere db places abort import1
```

Abort waits for the writer lock. It does not stop a running process and
cannot undo a published add. It removes the checkpoint without changing
the inventory. The abandoned files are now unreferenced. Review them
with `gc` and use `gc apply` to reclaim the space. Never run an older
writer or collector that does not recognize checkpoints on a directory
with an unfinished add.

### Composing directories

Build the parts independently. Give every add a different token, even
in different directories. Use the same field declaration in every part.
Column budgets can differ. The `columns.budget` in the composition request
governs new adds in the destination. Retrying an imported token returns
the original admission decisions under its recorded budget, even if a
fresh add of those bytes in the destination would decide differently.
Composition copies the finished segments into a new directory without
rebuilding the indexes. It needs disk space for a full copy. It neither
removes the inputs nor depends on them once the copy is complete.

Use `db NAME inspect` to get each directory number and generation. For
example, given two directories created without a settings file:

```sh
./sphere compose places > prepared.json <<'EOF'
{
  "declaration": null,
  "inputs": [
    {"path": "north", "directory": 1234, "generation": 2},
    {"path": "south", "directory": 5678, "generation": 3}
  ]
}
EOF
./sphere db places.compose audit
```

Replace the example numbers with the ones from inspection. For a
configured directory supply the settings object instead of null. Path
order in a declaration matters. Use at least two distinct directories.
Each must have a completed add and no checkpoint or deletions, even
deletions already removed by a merge. An empty add counts as completed.
The request is limited to 16 MiB.

The input order determines the result order. For example, if the first
input has 100 records and three rejections, ordinal 1 in the second
input becomes 101, not 98. The same rule applies to rejected records.
The segment order and local row numbers within each input stay the same.
Segment keys belong to the new directory. The original add tokens and
limits still work for retries.

Reserve both names, `places` and `places.compose`, before starting.
Neither may exist or be inside an input. Keep the inputs closed to
writers while choosing generations. Each snapshot is taken separately.
Once prepared, the stage is an ordinary directory for reading. Do not
write to it or change either name while publishing.

Check the exit status and save the complete preparation report before
publishing. It gives the input identities, offsets, segment and log key
translations, record counts and combined segment and log bytes. Keep
its unsigned 64-bit integers exact. Use the top-level `directory` and
`checksum` from that report, not the input numbers, to publish:

```sh
python3 -c 'import json; r=json.load(open("prepared.json")); print(json.dumps(
    {k: r[k] for k in ("directory", "checksum")}))' > identity.json
./sphere publish places < identity.json
```

If publication fails, repeat **publish** with the same identity. It
checks the inventory and opens its files. If the rename succeeded it
syncs the parent directory and confirms the same result. Otherwise it
can still publish the prepared stage. It does not need the inputs. Do
not start a writer on the result until publication is confirmed.

If both names exist, neither exists, or the identity differs, stop and
check the two paths. A failed preparation can leave a partial stage.
Do not publish a stage without a successful preparation report. A
second composition will not overwrite it. Inspect the failed attempt
and account for its disk space before trying another build.

### Publication and recovery

Use a local POSIX filesystem. The lock files must be writable even for
queries. Cooperating writers take turns. An open reader pins the inventory
until it has mapped every segment and mask. Collection waits for this step.
Existing mappings survive removal of the files. A slow reader holds
no pin while writing results, but its mappings can delay the release
of disk space until the response is finished.

`CURRENT` names one complete generation. Do not edit the files, infer a
generation from their names or replace the lock files. Open checks lengths,
headers, identities and masks. Audit also checks the contents of segments
and rejection logs. Checksums detect accidental damage. They do not protect
against deliberate changes.

Directory audit maps all the files named by the inventory before releasing
the reader lock. It checks file lengths at this step but waits to read the
contents. It checks and unmaps each rejection log in receipt order, then
each segment and its deletion mask in inventory order. If several files
are damaged, a wrong length can therefore be reported before a bad checksum
in an earlier file.

Audit still needs virtual address space for all the files. Unmapping a
file removes its pages from the process, not necessarily from the file
cache. Collection can remove a file while the audit runs, but its disk
space may remain in use until the audit reaches it and releases the mapping.

The writer replaces `ADD` after each batch. It names the staged segments
and the stable part of the rejection log. Only at the end of the input
does the writer publish the entire add in `CURRENT`, then remove `ADD`.
If both files describe the completed add, status reports no active add
and the next writer clears the checkpoint. A damaged checkpoint prevents
status, writes and collection, including abort. Do not remove files on
the assumption that a failed command did not publish.

A writer syncs new files and the directory before replacing `CURRENT`, then
syncs the directory again. If that last sync fails, the publication is
uncertain. Inspect the visible inventory and retry an add as described above.
A stopped initializer can leave a sibling named `places.init.NUMBER`. If
`places` does not exist, retry init. Do not remove a staging directory while
an initializer might still be using it. The recovery tests stop processes.
They do not simulate a power failure.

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
assignments. Audit a new segment before relying on it. Do not modify a
mapped file in place.

Segment formats `SPHERE11` through `SPHERE16` include a private tree of
bounding balls for each feature. Rebuild earlier experimental segments
from source. A point has no edges and records a zero leaf count. Each
line or ring supplies runs of up to sixteen consecutive edges. A ring's
last edge ends at its first vertex. A run never joins two rings.

The segment stores the leaf count and the binary tree in preorder.
Each node holds a three-dimensional centre and a radius, all binary64.
A parent encloses the arcs below it, not necessarily the balls around
them. Audit checks the bound against the original edge ends. A merge
copies each surviving tree unchanged, even when its row number changes.

Use `verify` in place of `query` to check the spatial candidate set, property
postings and combined result against a full scan for every request. This
checks traversal and indexing. It shares the geometry predicates with query.

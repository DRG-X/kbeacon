# GRAPH-001 fixture

`/fixture_unmatched_subscriber` subscribes to `/fixture_missing` without
a publisher. The recorder must capture the endpoint. The M1 temporal
rule evaluates the graph after the subscriber has waited ten seconds.

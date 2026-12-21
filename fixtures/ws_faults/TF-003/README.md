# TF-003 fixture

`/fixture_stale_broadcaster` emits a dynamic transform from `fixture_odom` to
`fixture_base` at about 10 Hz. Its stamps lag the container's wall clock by
three seconds. A snapshot must carry a dynamic frame with that parent and age
greater than the TF-003 threshold. The rule implementation belongs to M1.

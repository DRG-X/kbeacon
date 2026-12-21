from datetime import datetime, timezone
from math import sqrt

import pytest
from lens_core.models import TfFrame, TfSnapshot, TfTransform
from lens_core.transforms import TransformQuery, lookup_transform


def test_transform_composition_and_inverse_use_observed_geometry() -> None:
    tree = TfSnapshot(
        frames=[
            TfFrame(
                id="base",
                parent="map",
                is_static=True,
                latest_transform=TfTransform(
                    translation=(1, 0, 0), rotation=(0, 0, sqrt(0.5), sqrt(0.5))
                ),
            ),
            TfFrame(
                id="sensor",
                parent="base",
                is_static=True,
                latest_transform=TfTransform(
                    translation=(2, 0, 0), rotation=(0, 0, 0, 1)
                ),
            ),
        ]
    )
    forward = lookup_transform(
        tree, TransformQuery(source_frame="sensor", target_frame="map")
    )
    assert forward.status == "ok" and forward.transform is not None
    assert forward.path == ["sensor", "base", "map"]
    assert forward.transform.translation == pytest.approx((1, 2, 0))
    inverse = lookup_transform(
        tree, TransformQuery(source_frame="map", target_frame="sensor")
    )
    assert inverse.status == "ok" and inverse.transform is not None
    assert inverse.transform.translation == pytest.approx((-2, 1, 0))


def test_lookup_reports_missing_historical_samples_without_inventing_a_pose() -> None:
    tree = TfSnapshot(frames=[TfFrame(id="base", parent="map", is_static=False)])
    search = TransformQuery(
        source_frame="base",
        target_frame="map",
        at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    outcome = lookup_transform(tree, search)
    assert outcome.status == "unavailable_at_time"
    assert outcome.path == ["base", "map"]
    assert outcome.transform is None
    assert (
        lookup_transform(
            tree, search.model_copy(update={"target_frame": "missing"})
        ).status
        == "unknown_frame"
    )

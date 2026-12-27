"""Schedule complete parameter reads without aligning every node on one deadline."""

PERIOD = 60.0
FIRST_REFRESH_SPREAD = 20.0


def first_delay(node: str, schedule: list[tuple[str, bool, bool]]) -> float:
    """Advance the first repeat only, following the initial dispatch order."""
    readers = [name for name, parameters, _ in schedule if parameters]
    if len(readers) < 2 or node not in readers:
        return PERIOD
    rank = readers.index(node)
    return PERIOD - FIRST_REFRESH_SPREAD * (len(readers) - 1 - rank) / (
        len(readers) - 1
    )

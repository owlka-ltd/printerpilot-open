"""The recording floor is THE USER'S number, not ours.

He said 10 GB twice and it sat at 12 for weeks. Below the floor the recorder stops writing frames --
so this is the point at which watching a print quietly becomes not watching one, and rounding it up
"to be safe" takes a decision he had already made. Nothing pinned it, because every other test passes
its own `min_free_bytes`, which is exactly how a number drifts away from what someone asked for and
nobody notices.
"""
from printerpilot_hub.recorder import DEFAULT_MIN_FREE_BYTES, GB


def test_the_recording_floor_is_the_ten_gb_the_owner_asked_for():
    assert DEFAULT_MIN_FREE_BYTES == 10 * GB, (
        "the user asked for 10 GB twice. If this is being changed, it is his decision and not a tidy-up."
    )

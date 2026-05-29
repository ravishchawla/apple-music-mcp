from music_control import _canonical_id


def test_canonical_id_uppercases_and_pads():
    assert _canonical_id("f437eee4c589e40b") == "F437EEE4C589E40B"
    assert _canonical_id("FF") == "00000000000000FF"
    # Already-canonical input is unchanged.
    assert _canonical_id("21A94594CBC6561D") == "21A94594CBC6561D"

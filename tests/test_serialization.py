from music_library import hex_id, stars_from_rating100, rating100_from_stars, iso_from_nsdate


def test_hex_id_pads_to_16_uppercase():
    assert hex_id(2425546379691972125) == "21A94594CBC6561D"
    assert hex_id(255) == "00000000000000FF"


def test_stars_from_rating100():
    assert stars_from_rating100(0) == 0
    assert stars_from_rating100(100) == 5
    assert stars_from_rating100(60) == 3
    assert stars_from_rating100(None) == 0


def test_rating100_from_stars():
    assert rating100_from_stars(0) == 0
    assert rating100_from_stars(5) == 100
    assert rating100_from_stars(3) == 60


def test_rating100_from_stars_rejects_out_of_range():
    import pytest
    with pytest.raises(ValueError):
        rating100_from_stars(6)
    with pytest.raises(ValueError):
        rating100_from_stars(-1)


def test_iso_from_nsdate_none():
    assert iso_from_nsdate(None) is None

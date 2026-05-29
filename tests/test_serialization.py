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


# append to tests/test_serialization.py
from music_library import serialize_item


class _FakeArtist:
    def __init__(self, name): self._n = name
    def name(self): return self._n


class _FakeAlbum:
    def __init__(self, title, album_artist): self._t, self._aa = title, album_artist
    def title(self): return self._t
    def albumArtist(self): return self._aa


class _FakeItem:
    def __init__(self):
        self._pid = 2425546379691972125
    def persistentID(self): return self._pid
    def title(self): return "Waat Laga Denge"
    def artist(self): return _FakeArtist("Vijay Deverakonda")
    def album(self): return _FakeAlbum("Liger", "Various")
    def genre(self): return "Bollywood"
    def totalTime(self): return 215000          # ms
    def rating(self): return 80
    def playCount(self): return 12
    def lastPlayedDate(self): return None
    def year(self): return 2022


def test_serialize_item_shape():
    d = serialize_item(_FakeItem())
    assert d["id"] == "21A94594CBC6561D"
    assert d["name"] == "Waat Laga Denge"
    assert d["artist"] == "Vijay Deverakonda"
    assert d["album"] == "Liger"
    assert d["albumArtist"] == "Various"
    assert d["genre"] == "Bollywood"
    assert d["durationSeconds"] == 215
    assert d["rating"] == 4
    assert d["playCount"] == 12
    assert d["lastPlayed"] is None
    assert d["year"] == 2022

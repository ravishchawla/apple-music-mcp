from music_library import match_track


TRACK = {
    "id": "21A94594CBC6561D", "name": "Waat Laga Denge", "artist": "Vijay Deverakonda",
    "album": "Liger", "albumArtist": "Various", "genre": "Bollywood",
}


def test_match_track_substring_case_insensitive():
    assert match_track(TRACK, "waat") is True
    assert match_track(TRACK, "DEVERAKONDA") is True
    assert match_track(TRACK, "liger") is True
    assert match_track(TRACK, "techno") is False


def test_match_track_field_scoped():
    assert match_track(TRACK, "liger", field="album") is True
    assert match_track(TRACK, "liger", field="artist") is False


def test_match_track_empty_query_matches_all():
    assert match_track(TRACK, "") is True
    assert match_track(TRACK, None) is True

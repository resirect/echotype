"""Listening stats: plays, time, lines, per day; saved locally."""
import datetime
import json

from echotype import stats


def test_plays_time_and_lines(tmp_path):
    path = tmp_path / 'stats.json'
    st = stats.Stats(path)
    st.loaded('Someone - Song')
    for _ in range(5):                     # 25 s: not yet a play
        st.listened('Someone - Song', 5, 1, 180, day='2026-12-01')
    assert st.top()[0]['plays'] == 0
    st.listened('someone - song', 5, 2, 180, day='2026-12-01')   # 30 s, same song any case
    st.listened('Someone - Song', 5, 0, 180, day='2026-12-01')
    song = st.top()[0]
    assert song['plays'] == 1 and song['seconds'] == 35 and song['lines'] == 7
    st.loaded('Someone - Song')            # played again
    st.listened('Someone - Song', 40, 3, 180, day='2026-12-03')
    assert st.top()[0]['plays'] == 2
    st.listened('Other - Short', 6, 0, 10, day='2026-12-03')       # half of a 10 s song
    assert [s['plays'] for s in st.top()] == [2, 1]
    until = datetime.date(2026, 12, 3)
    assert st.totals(1, until) == (46, 3)
    assert st.totals(7, until) == (81, 10) == st.totals(None, until)
    assert st.songs_since(1, until) == 2
    st.save()                              # throttled: not written yet
    assert not path.exists()
    st.save(force=True)
    again = stats.Stats(path)
    assert again.top()[0]['plays'] == 2 and json.loads(path.read_text())['days']['2026-12-01'][1] == 7
    again.clear()
    assert stats.Stats(path).top() == []


def test_broken_file_starts_fresh(tmp_path):
    path = tmp_path / 'stats.json'
    path.write_text('[1, 2')
    assert stats.Stats(path).top() == []
    path.write_text('[]')
    assert stats.Stats(path).data == {'songs': {}, 'days': {}}


def test_duration_text():
    assert stats.duration_text(59) == '0 min'
    assert stats.duration_text(3 * 3600 + 7 * 60) == '3 h 07 min'

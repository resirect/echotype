from echotype.captions import build, estimate_words, groups, HOLD_GAP
from echotype.lrc import parse_lrc


def track(text, duration=60, count=2):
    return build(parse_lrc(text), duration, count)


def test_words_reveal_one_by_one_within_group():
    t = track('[00:01.00]<00:01.00>one <00:01.50>two <00:02.00>three\n[00:03.00]\n')
    assert t.at(1.2) == 'ONE'
    assert t.at(1.6) == 'ONE TWO'
    assert t.at(2.1) == 'THREE'
    assert t.at(2.9) == 'THREE'


def test_held_note_honours_explicit_end():
    # last word at 1.0, end marker at 6.0: no timeout may clear it early
    t = track('[00:01.00]<00:01.00>hold\n[00:06.00]\n[00:20.00]<00:20.00>next\n')
    assert t.at(5.5) == 'HOLD'
    assert t.at(6.5) == '' and t.in_music(6.5)


def test_short_pause_keeps_caption_no_music_flash():
    t = track('[00:01.00]<00:01.00>a\n[00:01.50]\n[00:02.40]<00:02.40>b\n')
    assert 2.4 - 1.5 < HOLD_GAP
    assert t.at(2.0) == 'A' and not t.in_music(2.0)


def test_line_timed_estimate_and_manual_break():
    t = track('[00:10.00]alpha | beta gamma delta\n[00:30.00]x\n', count=3)
    assert t.at(10.05) == 'ALPHA'
    words = estimate_words(10, 30, 'one two three')
    assert words[0][0] == 10 and words[-1][0] < 12  # short line not stretched over 20 s


def test_groups_pipe_overrides_count():
    out = groups([(0, 'a b | c d e')], 2, True)
    assert [[w for _, w in g] for g in out] == [['a', 'b'], ['c', 'd', 'e']]


def test_intro_is_music():
    t = track('[00:12.00]late start\n')
    assert t.in_music(3.0)

from echotype import lrc
from echotype.lrc import (durations_match, lines_with_ends, parse_lrc, parse_ttml, parse_yrc,
                          serialize, tags, timing_kind, title_variants)


def test_parse_enhanced_and_end_marker():
    rows = parse_lrc('[00:01.00]<00:01.00>Hello <00:01.50>world\n[00:02.20]\n')
    assert rows[0] == (1.0, 'Hello world', [(1.0, 'Hello'), (1.5, 'world')])
    assert rows[1] == (2.2, '', [])


def test_offset_follows_spec_but_legacy_files_keep_their_sign():
    assert parse_lrc('[offset:+500]\n[00:10.00]a')[0][0] == 9.5
    legacy = '[tool:EchoType phonetic vocal alignment]\n[offset:-300]\n[00:10.00]a'
    assert abs(parse_lrc(legacy)[0][0] - 9.7) < 1e-9


def test_repeated_stamps_and_tags():
    text = '[ar:Someone]\n[00:01.00][00:05.00]Chorus\n'
    assert [r[0] for r in parse_lrc(text)] == [1.0, 5.0]
    assert tags(text) == {'ar': 'Someone'}


def test_serialize_roundtrip_keeps_phrase_at_end_marker():
    lines = [(1.0, 'a b', [(1.0, 'a'), (1.4, 'b')], 2.0), (2.0, 'c', [], None)]
    text = serialize(lines)
    rows = parse_lrc(text)
    assert [r[1] for r in rows] == ['a b', 'c']  # end marker at 2.0 dropped, phrase kept
    assert lines_with_ends(serialize([(1.0, 'x', [], 1.8)])) == [(1.0, 'x', [], 1.8)]


def test_timing_kind():
    assert timing_kind('[00:01.00]a\n') == 'line'
    assert timing_kind('[00:01.00]<00:01.00>a\n') == 'word'
    assert timing_kind('[00:01.00]<00:01.00>a\n[00:02.00]b\n') == 'mixed'
    assert timing_kind('plain') == 'none'


def test_title_variants_and_duration():
    assert title_variants('Song (Official Music Video) [abc123]')[-1] == 'Song'
    assert 'Song' in title_variants('Song (slowed + reverb)')
    assert durations_match(200, 201.5) and not durations_match(200, 230)


def test_yrc_and_ttml():
    yrc = '[1000,1500](1000,400,0)Hi (1400,600,0)there'
    rows = parse_lrc(parse_yrc(yrc))
    assert rows[0][2] == [(1.0, 'Hi'), (1.4, 'there')] and rows[1] == (2.5, '', [])
    ttml = ('<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="1.0s" end="2.0s">'
            '<span begin="1.0s" end="1.3s">Hey</span> <span begin="1.3s" end="2.0s">you</span>'
            '</p></div></body></tt>')
    text, word = parse_ttml(ttml)
    assert word and parse_lrc(text)[0][2] == [(1.0, 'Hey'), (1.3, 'you')]


def test_move_lines_keeps_words_and_header():
    text = '[ar:A]\n[offset:500]\n[00:01.000]<00:01.000>one <00:01.500>two\n[00:03.000]three\n[00:04.000]\n'
    moved = lrc.move_lines(text, {0: 2.0})
    assert '[ar:A]' in moved and 'offset' not in moved
    rows = lrc.body_lines(moved)
    assert rows[0][0] == 2.0 and [t for t, _ in rows[0][2]] == [2.0, 2.5]
    assert rows[1][0] == 2.5  # the offset (+0.5 s sooner) is baked in, unmoved line stays put
    assert any(not body for _, body, _ in lrc.parse_lrc(moved))  # clear marker survives


def test_flagged():
    assert lrc.flagged('[x-echotype-flagged:1.50,20.25]\n[00:01.50]a\n') == [1.5, 20.25]

from echotype import lrc, romanize


def test_tables_are_complete():
    assert (len(romanize._INITIALS), len(romanize._VOWELS), len(romanize._FINALS)) == (19, 21, 28)
    assert len(romanize._CYRILLIC) >= 33 and len(romanize._GREEK) == 25


def test_romanize():
    r = romanize.romanize
    assert r('Привет, мир') == 'Privet, mir'
    assert r('Если ты') == 'Yesli ty'
    assert r('щука и объект') == 'shchuka i obyekt'
    assert r('Її голос') == 'Yiyi holos'
    assert r('Привіт', True) == 'Pryvit'
    assert r('안녕하세요') == 'annyeonghaseyo'
    assert r('사랑해 널') == 'saranghae neol'
    assert r('한국어') == 'hangugeo'
    assert r('빨리') == 'ppalli'
    assert r('ありがとう') == 'arigatou'
    assert r('きょうはちょっと') == 'kyouhachotto'
    assert r('マッチ') == 'matchi'
    assert r('ラーメン パーティー') == 'raamen paatii'
    assert r('Καλημέρα κόσμε') == 'Kalimera kosme'
    assert r('ουρανός') == 'ouranos'
    assert r('hello there, café') == '' and r('123') == ''
    assert r('東京の夜') == '' and r('你好') == ''          # needs a dictionary
    assert r('baby 사랑') == 'baby sarang'


def song(n=6):
    return ''.join('[00:%02d.00]line %d\n[00:%02d.00]перевод %d\n' % (i * 3, i, i * 3, i) for i in range(1, n))


def test_bilingual_files_are_split_and_survive_retiming():
    text = lrc.split_bilingual('[ar:Someone]\n' + song())
    assert [row[1] for row in lrc.body_lines(text)] == ['line %d' % i for i in range(1, 6)]
    assert lrc.second_lines(text)['tr'] == {i: 'перевод %d' % (i + 1) for i in range(5)}
    assert lrc.tags(text)['ar'] == 'Someone' and lrc.timing_kind(text) == 'line'
    moved = lrc.move_lines(text, {2: 9.5})
    assert lrc.second_lines(moved)['tr'][2] == 'перевод 3'
    assert lrc.split_bilingual(text) == text               # nothing left to split
    edited = text + '[00:40.00]a new line\n'
    assert lrc.second_lines(edited) == {'tr': {}, 'ro': {}}  # numbers no longer fit


def test_ordinary_files_are_not_split():
    plain = ''.join('[00:%02d.00]line %d\n' % (i, i) for i in range(1, 8))
    assert lrc.split_bilingual(plain) == plain
    chorus = ''.join('[00:%02d.00]oh\n[00:%02d.00]oh\n' % (i, i) for i in range(1, 8))
    assert lrc.split_bilingual(chorus) == chorus
    assert lrc.split_bilingual('') == ''


def test_three_per_stamp_is_original_romanized_translation():
    text = ''.join('[00:%02d.00]夜%d\n[00:%02d.00]yoru %d\n[00:%02d.00]night %d\n' % (i, i, i, i, i, i)
                   for i in range(1, 7))
    second = lrc.second_lines(lrc.split_bilingual(text))
    assert second['ro'][0] == 'yoru 1' and second['tr'][5] == 'night 6'


def test_ttml_translations():
    text, _ = lrc.parse_ttml(
        '<tt xmlns:ttm="urn:m" xmlns:itunes="urn:i"><head><iTunesMetadata><transliterations><transliteration>'
        '<text for="L2">yoru</text></transliteration></transliterations></iTunesMetadata></head><body><div>'
        '<p begin="1s" end="2s" itunes:key="L1">hola<span ttm:role="x-translation">hello</span></p>'
        '<p begin="3s" end="4s" itunes:key="L2">夜</p></div></body></tt>')
    assert [row[1] for row in lrc.body_lines(text)] == ['hola', '夜']
    assert lrc.second_lines(text) == {'tr': {0: 'hello'}, 'ro': {1: 'yoru'}}


def test_match_by_time():
    text = '[00:01.00]a\n[00:05.00]b\n'
    assert lrc.match_by_time(text, '[00:01.10]x\n[00:09.00]y\n') == {0: 'x'}
    assert lrc.match_by_time(text, None) == {}


def test_export():
    text = ('[x-echotype-source:S]\n[x-echotype-lines:2]\n[x-echotype-tr-0:hi]\n'
            '[00:01.000]<00:01.000>one <00:01.500>two\n[00:03.000]\n[00:10.000]<00:10.000>three\n')
    word = lrc.export(text, 'word', {'ti': 'T', 'ar': ''}, .5, 62)
    assert word.startswith('[ti:T]\n[length:1:02]\n[re:EchoType]\n') and 'x-echotype' not in word
    assert '[00:01.500]<00:01.500>one <00:02.000>two\n[00:03.500]\n' in word
    assert lrc.parse_lrc(word)[0][2] == [(1.5, 'one'), (2.0, 'two')]      # reads back
    assert not lrc.legacy_alignment(word)
    assert '<' not in lrc.export(text, 'line') and lrc.timing_kind(lrc.export(text, 'line')) == 'line'
    assert lrc.export(text, 'txt') == 'one two\nthree\n'
    srt = lrc.export(text, 'srt', duration=62)
    assert srt.startswith('1\n00:00:01,000 --> 00:00:03,000\none two\n\n2\n00:00:10,000 --> 00:00:12,500')

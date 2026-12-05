"""Uploads with messy names (uploader as artist, "Artist - Song (Sped Up)" as
title) find real lyrics instead of falling back to a transcription."""
import json

import pytest

from echotype import lrc, providers, store


def test_search_names_take_the_artist_out_of_the_title():
    assert lrc.search_names('Some Singer - Night Drive __ Sped Up', 'uploader123') == [
        ('Some Singer - Night Drive __ Sped Up', 'uploader123'), ('Night Drive __ Sped Up', 'Some Singer')]
    assert lrc.search_names('Night Drive', 'Some Singer - Topic') == [('Night Drive', 'Some Singer')]
    assert lrc.search_names('Night Drive', 'Some SingerVEVO') == [('Night Drive', 'Some Singer')]
    assert lrc.search_names('Night Drive', 'Some Singer') == [('Night Drive', 'Some Singer')]


def test_same_song_by_folder_name():
    names = lrc.search_names('Some Singer - Night Drive (slowed + reverb)', 'uploader123')
    assert lrc.same_song('Some Singer - Topic - Night Drive', names)
    assert lrc.same_song('Some Singer - Night Drive', names)
    assert not lrc.same_song('Other Band - Night Drive', names)
    assert not lrc.same_song('Some Singer - Night Driver', names)
    assert not lrc.same_song('Some Singer - Day', names)


def test_words_only():
    text = '[x-echotype-source:X]\n[00:01.00]Hello <00:01.50>there\n[00:02.00]\n[00:03.00]second line\n'
    assert lrc.words_only(text) == 'Hello there\nsecond line'
    assert lrc.words_only('[Chorus]\nfirst\n\nsecond') == 'first\nsecond'


def write(root, folder, key, text):
    path = root / folder / ('%s --%s.lrc' % (folder, key))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def test_words_from_another_version_in_the_library(tmp_path):
    metadata = {'xesam:title': 'Some Singer - Night Drive __ Sped Up', 'xesam:artist': ['uploader123'],
                'mpris:length': 140_000_000}
    own = store.recording_key(metadata)[:12]
    write(tmp_path, 'uploader123 - Some Singer - Night Drive __ Sped Up', own,
          '[x-echotype-source:transcribed by Whisper (may contain mistakes)]\n[00:01.00]misheard\n'
          '[00:02.00]words\n[00:03.00]here\n')
    assert store.words_from_same_song(metadata, tmp_path) is None   # its own transcription is no source
    write(tmp_path, 'Some Singer - Topic - Night Drive', 'aaaaaaaaaaaa',
          '[x-echotype-source:LRCLIB]\n[00:01.00]one two\n[00:02.00]three four\n[00:03.00]five six\n')
    words, folder = store.words_from_same_song(metadata, tmp_path)
    assert words == 'one two\nthree four\nfive six' and folder == 'Some Singer - Topic - Night Drive'


def test_lrclib_keeps_the_words_of_another_length(monkeypatch):
    original = {'trackName': 'Night Drive', 'artistName': 'Some Singer', 'duration': 180,
                'syncedLyrics': '[00:01.00]one two\n[00:03.00]three four\n', 'plainLyrics': 'one two\nthree four'}

    def request(url, params):
        if url.endswith('/get'):
            return None
        return [original] if params['artist_name'] == 'Some Singer' else []
    monkeypatch.setattr(providers, 'request', request)
    with pytest.raises(LookupError):
        providers.lrclib('Some Singer - Night Drive __ Sped Up', 'uploader123', '', 140)
    result = providers.lrclib('Night Drive __ Sped Up', 'Some Singer', '', 140)
    assert result.text == 'one two\nthree four' and result.plain
    assert result.source == 'LRCLIB · words of another version'
    # Same length: the timing is used as it is.
    assert providers.lrclib('Night Drive', 'Some Singer', '', 180).text == original['syncedLyrics']


def test_fetch_tries_the_name_from_the_title(monkeypatch, tmp_path):
    monkeypatch.setattr(providers, '_cache_path', lambda metadata: tmp_path / 'cache.json')
    tried = []

    def lrclib(title, artist, album, duration):
        tried.append((title, artist))
        if artist == 'Some Singer':
            return providers.Result('[00:01.00]one\n[00:02.00]two\n', 'LRCLIB')
        raise LookupError('nothing')
    monkeypatch.setattr(providers, 'lrclib', lrclib)
    result = providers.fetch({'xesam:title': 'Some Singer - Night Drive', 'xesam:artist': ['uploader123']})
    assert result.source == 'LRCLIB'
    assert tried == [('Some Singer - Night Drive', 'uploader123'), ('Night Drive', 'Some Singer')]
    assert json.loads((tmp_path / 'cache.json').read_text())['source'] == 'LRCLIB'

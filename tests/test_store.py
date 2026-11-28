import importlib.util
import os
from pathlib import Path

import pytest

from echotype import store

OLD = Path(os.environ.get('ECHOTYPE_1X_STORE', '/nonexistent'))  # lyric_store.py of EchoType 1.x


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))


META = {'xesam:title': 'Song', 'xesam:artist': ['A', 'B'], 'mpris:length': 200_000_000,
        'xesam:url': 'https://example.invalid/x'}


@pytest.mark.skipif(not OLD.exists(), reason='EchoType 1.x not present')
def test_recording_key_matches_echotype_1():
    spec = importlib.util.spec_from_file_location('old_store', OLD)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    assert store.recording_key(META) == old.recording_key(META)


def test_library_save_read_undo():
    store.save_library(META, 'v1')
    store.save_library(META, 'v2')
    assert store.read_library(META) == 'v2'
    assert store.undo_library(META) == 'v1'
    assert store.read_library(META) == 'v1'
    path = store.find_library(store.recording_key(META))
    assert path.parent.name == 'A_ B - Song'  # same sanitising as 1.x


def test_settings_persist_and_reset_keeps_offsets(tmp_path):
    s = store.Settings()
    s.set('words', 3)
    s.set('song_offsets', {'k': .2})
    assert store.Settings()['words'] == 3
    s.reset()
    assert s['words'] == 2 and s['song_offsets'] == {'k': .2}


def test_sidecar(tmp_path):
    audio = tmp_path / 'song.mp3'
    audio.write_bytes(b'x')
    (tmp_path / 'song.lrc').write_text('[00:01.00]hi')
    path, text = store.sidecar_lyrics({'xesam:url': audio.as_uri()})
    assert path.name == 'song.lrc' and text.startswith('[00:01')


def test_found_across_players_by_label_and_length(tmp_path):
    audio = tmp_path / 'x.mp3'
    audio.write_bytes(b'x')
    folder = store.library_dir() / 'Some Artist - Some Song'
    folder.mkdir(parents=True)
    (folder / 'Some Artist - Some Song --aaaaaaaaaaaa.lrc').write_text('[length:02:42]\n[00:01.00]hi\n')
    meta = {'xesam:title': 'Some Song', 'xesam:artist': ['Some Artist'], 'mpris:length': 161_900_000,
            'xesam:url': audio.as_uri()}
    assert store.read_library(meta).endswith('hi\n')
    wrong_length = {k: v for k, v in meta.items() if k != 'xesam:url'}
    wrong_length['mpris:length'] = 300_000_000
    assert store.read_library(wrong_length) is None

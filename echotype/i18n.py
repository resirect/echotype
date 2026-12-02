"""Translations of the interface.

Strings are marked with ``_('...')`` (and ``ngettext`` for counts). The
translations are plain gettext ``.po`` files in ``echotype/data/locale``,
read directly when EchoType starts, so no build step is needed for any way
of installing it. The language follows the system (LANGUAGE, LC_ALL,
LC_MESSAGES, LANG) unless Tab → Display → Language picks one.

To add a language: copy ``ru.po`` to ``<code>.po``, translate the msgstr
lines, set its Plural-Forms, and add it to LANGUAGES and PLURALS.
"""
import ast
import json
import os
import re
from pathlib import Path

LOCALE_DIR = Path(__file__).resolve().parent / 'data' / 'locale'
# code -> name shown in its own language
LANGUAGES = {'en': 'English', 'ru': 'Русский'}
# code -> n -> index of the plural form (the .po's Plural-Forms, as Python)
PLURALS = {
    'ru': lambda n: 0 if n % 10 == 1 and n % 100 != 11 else
    1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2,
}

_catalog = {}
_plural = None
_language = 'en'


def system_language():
    """The first supported language the environment asks for, as gettext reads
    it: LANGUAGE (a list) first, then the first of LC_ALL, LC_MESSAGES, LANG
    that is set."""
    for variable in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = os.environ.get(variable)
        if not value:
            continue
        for part in value.split(':'):
            code = part.split('.')[0].split('@')[0].split('_')[0].lower()
            if code in LANGUAGES:
                return code
        if variable != 'LANGUAGE':
            return 'en'
    return 'en'


def _unquote(text):
    return ast.literal_eval(text) if text.startswith('"') else ''


def parse_po(text):
    """{msgid: msgstr or [plural forms]} plus the header; fuzzy and empty
    entries are left out."""
    entries, current, key, fuzzy = {}, {}, None, False

    def flush():
        nonlocal current, fuzzy
        msgid = current.get('msgid')
        if msgid is not None and not fuzzy:
            if 'msgid_plural' in current:
                forms = [current[k] for k in sorted(k for k in current if k.startswith('msgstr['))]
                if forms and all(forms):
                    entries[(msgid, current['msgid_plural'])] = forms
            elif current.get('msgstr'):
                entries[msgid] = current['msgstr']
        current, fuzzy = {}, False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            key = None
            continue
        if line.startswith('#,') and 'fuzzy' in line:
            fuzzy = True
            continue
        if line.startswith('#'):
            continue
        match = re.match(r'(msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(".*")$', line)
        if match:
            key = match.group(1)
            if key == 'msgid' and 'msgid' in current:
                flush()
            current[key] = _unquote(match.group(2))
        elif line.startswith('"') and key:
            current[key] += _unquote(line)
    flush()
    return entries


def load(language):
    """Switch to *language* ('' = the system's)."""
    global _catalog, _plural, _language
    code = language if language in LANGUAGES else system_language()
    _language, _catalog, _plural = code, {}, None
    if code == 'en':
        return code
    try:
        entries = parse_po((LOCALE_DIR / (code + '.po')).read_text(encoding='utf-8'))
    except OSError:
        _language = 'en'
        return 'en'
    entries.pop('', None)
    _catalog = entries
    _plural = PLURALS.get(code, lambda n: 0 if n == 1 else 1)
    return code


def language():
    return _language


def _(text):
    return _catalog.get(text, text)


def ngettext(singular, plural, n):
    forms = _catalog.get((singular, plural))
    if forms and _plural:
        index = _plural(n)
        if 0 <= index < len(forms):
            return forms[index]
    return singular if n == 1 else plural


def _saved_language():
    from .store import config_dir
    try:
        return json.loads((config_dir() / 'settings.json').read_text()).get('language', '')
    except (OSError, ValueError, AttributeError):
        return ''


# Chosen once at import, before any module builds labels.
load(_saved_language())

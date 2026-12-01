"""Latin spelling of lyrics in other scripts, without any dictionary.

Letter-by-letter tables: good enough to sing along with, not a scholarly
transliteration. Japanese is only spelled out when a line has no kanji, and
Chinese never is (both need a dictionary); for those the lyrics source may
carry its own romanization.
"""
import re
import unicodedata

_CYRILLIC = dict(zip('абвгдежзийклмнопрстуфхцчшщ',
                     'a b v g d e zh z i y k l m n o p r s t u f kh ts ch sh shch'.split()))
_CYRILLIC.update({'ъ': '', 'ь': '', 'ё': 'yo', 'ы': 'y', 'э': 'e', 'ю': 'yu', 'я': 'ya', 'ў': 'w',
                  'ђ': 'đ', 'ј': 'j', 'љ': 'lj', 'њ': 'nj', 'ћ': 'ć', 'џ': 'dž', 'ѓ': 'gj', 'ќ': 'kj'})
# Ukrainian reads several letters differently from Russian.
_UKRAINIAN = {**_CYRILLIC, 'г': 'h', 'ґ': 'g', 'и': 'y', 'і': 'i', 'ї': 'yi', 'й': 'y', 'є': 'ye', "'": '', '’': ''}

_GREEK_PAIRS = (('ου', 'ou'), ('αι', 'ai'), ('ει', 'ei'), ('οι', 'oi'), ('γγ', 'ng'), ('γκ', 'gk'),
                ('γχ', 'nch'), ('μπ', 'mp'), ('ντ', 'nt'))
_GREEK = dict(zip('αβγδεζηθικλμνξοπρσςτυφχψω',
                  'a v g d e z i th i k l m n x o p r s s t y f ch ps o'.split()))

_INITIALS = 'g kk n d tt r m b pp s ss _ j jj ch k t p h'.split()
_VOWELS = 'a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i'.split()
_FINALS = '_ k k k n n n t l k m l l l p l m p p t t ng t t k t p t'.split()
# A final consonant followed by a vowel is spoken as that vowel's first sound.
_LIAISON = {1: 'g', 2: 'kk', 4: 'n', 7: 'd', 8: 'r', 16: 'm', 17: 'b', 19: 's', 20: 'ss', 22: 'j',
            23: 'ch', 24: 'k', 25: 't', 26: 'p', 27: ''}

_KANA_ROWS = {
    'a i u e o': 'あいうえお', 'ka ki ku ke ko': 'かきくけこ', 'sa shi su se so': 'さしすせそ',
    'ta chi tsu te to': 'たちつてと', 'na ni nu ne no': 'なにぬねの', 'ha hi fu he ho': 'はひふへほ',
    'ma mi mu me mo': 'まみむめも', 'ya yu yo': 'やゆよ', 'ra ri ru re ro': 'らりるれろ', 'wa o n': 'わをん',
    'ga gi gu ge go': 'がぎぐげご', 'za ji zu ze zo': 'ざじずぜぞ', 'da ji zu de do': 'だぢづでど',
    'ba bi bu be bo': 'ばびぶべぼ', 'pa pi pu pe po': 'ぱぴぷぺぽ', 'a i u e o ': 'ぁぃぅぇぉ', 'vu': 'ゔ'}
_KANA = {c: r for row, chars in _KANA_ROWS.items() for r, c in zip(row.split(), chars)}
_SMALL_Y = {'ゃ': 'a', 'ゅ': 'u', 'ょ': 'o'}
_SMALL_VOWEL = {'ぁ': 'a', 'ぃ': 'i', 'ぅ': 'u', 'ぇ': 'e', 'ぉ': 'o'}


def _case(source, target):
    return target[:1].upper() + target[1:] if source.isupper() else target


def _hangul(text):
    out = []
    for i, c in enumerate(text):
        code = ord(c) - 0xAC00
        if not 0 <= code < 11172:
            out.append(c)
            continue
        initial, vowel, final = code // 588, code % 588 // 28, code % 28
        before = ord(text[i - 1]) - 0xAC00 if i else -1
        start = '' if _INITIALS[initial] == '_' else _INITIALS[initial]
        if 0 <= before < 11172 and before % 28 == 8 and initial == 5:
            start = 'l'     # ㄹㄹ
        following = ord(text[i + 1]) - 0xAC00 if i + 1 < len(text) else -1
        end = '' if not final else _FINALS[final]
        if final in _LIAISON and 0 <= following < 11172 and following // 588 == 11:
            end = _LIAISON[final]
        out.append(start + _VOWELS[vowel] + end)
    return ''.join(out)


def _kana(text):
    text = ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヴ' else c for c in text)
    out, double = [], False
    for c in text:
        last = out[-1] if out else ''
        if c == 'っ':
            double = True
            continue
        if c in _SMALL_Y and last.endswith('i') and len(last) > 1:
            out[-1] = last[:-1] + ('' if last in ('shi', 'chi', 'ji') else 'y') + _SMALL_Y[c]
            continue
        if c in _SMALL_VOWEL and last in ('fu', 'vu', 'te', 'de', 'chi', 'shi', 'ji', 'tsu', 'u'):
            out[-1] = ('w' if last == 'u' else last[:-1]) + _SMALL_VOWEL[c]
            continue
        if c == 'ー':
            if last[-1:] in tuple('aiueo'):
                out.append(last[-1])
            continue
        value = _KANA.get(c, c)
        if double and value[:1].isalpha():
            value = ('t' if value.startswith('ch') else value[:1]) + value
        double = False
        out.append(value)
    return ''.join(out)


def _table(text, table):
    out = []
    for i, c in enumerate(text):
        value = table.get(c.lower())
        if value is None:
            out.append(c)
            continue
        if table is not _GREEK and c.lower() == 'е' and (i == 0 or not text[i - 1].isalpha()
                                                          or text[i - 1].lower() in 'аеёиоуыэюяьъ'):
            value = 'ye' if table is _CYRILLIC else value
        out.append(_case(c, value))
    return ''.join(out)


def _greek(text):
    text = ''.join(c for c in unicodedata.normalize('NFD', text) if not unicodedata.combining(c))
    for pair, value in _GREEK_PAIRS:
        text = re.sub(pair, lambda m, v=value: _case(m[0][0], v), text, flags=re.I)
    return _table(text, _GREEK)


def is_ukrainian(text):
    return any(c in text.lower() for c in 'іїєґ')


def scripts(text):
    """Names of the scripts used by the letters of ``text``."""
    return {unicodedata.name(c, '').split(' ')[0] for c in text if c.isalpha()}


def romanize(text, ukrainian=False):
    """Latin spelling of ``text``, or '' when it needs none or cannot be done."""
    found = scripts(text)
    foreign = found - {'LATIN', 'FULLWIDTH', 'MODIFIER', 'FEMININE', 'MASCULINE'}
    if not foreign:
        return ''
    result = text
    if 'CYRILLIC' in foreign:
        local = ukrainian or is_ukrainian(text)
        result = _table(result, _UKRAINIAN if local else _CYRILLIC)
    if 'GREEK' in foreign:
        result = _greek(result)
    if 'HANGUL' in foreign:
        result = _hangul(result)
    if foreign & {'HIRAGANA', 'KATAKANA', 'KATAKANA-HIRAGANA'}:
        result = _kana(result)
    left = scripts(result) - {'LATIN', 'FULLWIDTH', 'MODIFIER', 'KATAKANA-HIRAGANA'}
    return '' if left else ' '.join(result.split())

"""Collect every _('...') / ngettext('...', '...', n) string and update the .po files.

    python tools/update_po.py          # adds new strings (empty msgstr), marks gone ones obsolete

Existing translations are kept. Run it after changing interface text, then
translate the empty msgstr lines in echotype/data/locale/*.po.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from echotype.i18n import LOCALE_DIR, parse_po  # noqa: E402

# Not literals in the interface code: progress messages the alignment worker prints.
EXTRA = ['Aligning words', 'Done', 'Listening to the vocals', 'Loading aligner model',
         'Loading aligner model (first use downloads 1.2 GB)',
         'Loading transcription model (first use downloads it)', 'Loading vocal separator',
         'No freely licensed aligner for this language', 'Re-checking unsure lines',
         'Separating vocals (first time for this song: a few minutes)', 'Transcribing']


def collect():
    found = {}
    for path in sorted((ROOT / 'echotype').rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            args = node.args
            where = '%s:%d' % (path.relative_to(ROOT), node.lineno)
            if node.func.id == '_' and args and isinstance(args[0], ast.Constant):
                found.setdefault(args[0].value, []).append(where)
            elif node.func.id == 'ngettext' and len(args) >= 2 and all(
                    isinstance(a, ast.Constant) for a in args[:2]):
                found.setdefault((args[0].value, args[1].value), []).append(where)
    for text in EXTRA:
        found.setdefault(text, []).append('echotype/align/worker.py')
    return found


def quote(text):
    out = text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\t', '\\t')
    return '"%s"' % out


def write(path, found, old, header, forms):
    lines = [header.rstrip('\n'), '']
    for key, places in found.items():
        lines.append('#: ' + ' '.join(places[:3]))
        if isinstance(key, tuple):
            lines += ['msgid ' + quote(key[0]), 'msgid_plural ' + quote(key[1])]
            previous = old.get(key) or [''] * forms
            lines += ['msgstr[%d] %s' % (i, quote(previous[i] if i < len(previous) else ''))
                      for i in range(forms)]
        else:
            lines += ['msgid ' + quote(key), 'msgstr ' + quote(old.get(key, ''))]
        lines.append('')
    gone = [k for k in old if k and k not in found and not isinstance(k, tuple)]
    for key in gone:
        lines += ['#~ msgid ' + quote(key), '#~ msgstr ' + quote(old[key]), '']
    path.write_text('\n'.join(lines), encoding='utf-8')
    return len(found), sum(1 for k in found if k not in old), len(gone)


def main():
    found = collect()
    for path in sorted(LOCALE_DIR.glob('*.po')):
        text = path.read_text(encoding='utf-8')
        header = text.split('\n\n', 1)[0]
        forms = 3 if 'nplurals=3' in header else 2
        total, new, gone = write(path, found, parse_po(text), header, forms)
        print('%s: %d strings, %d new, %d obsolete' % (path.name, total, new, gone))


if __name__ == '__main__':
    main()

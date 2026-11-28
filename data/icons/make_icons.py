"""Regenerate EchoType's icons ("Night": a stack of caption cards).

    python data/icons/make_icons.py

Writes the full-colour SVG, the symbolic SVG and a 256 px PNG (the PNG needs
rsvg-convert).
"""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_ID = 'io.github.resirect.EchoType'

CARD_BACK, CARD_MIDDLE, CARD_FRONT = '#3b3b3d', '#29292b', '#151515'
TEXT, LIT = '#f2f2f2', '#ffc233'

# 128 px grid. Two cards peek out behind the front one; the front card shows
# a caption line and the line being sung, its first word lit.
COLOUR = f'''<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <rect x="30" y="16" width="68" height="50" rx="12" fill="{CARD_BACK}"/>
  <rect x="21" y="27" width="86" height="60" rx="14" fill="{CARD_MIDDLE}"/>
  <rect x="12" y="40" width="104" height="76" rx="17" fill="{CARD_FRONT}"/>
  <rect x="12.5" y="40.5" width="103" height="75" rx="16.5" fill="none" stroke="#ffffff" stroke-opacity=".1"/>
  <rect x="28" y="62.8" width="52" height="13" rx="6.5" fill="{TEXT}"/>
  <rect x="28" y="84.8" width="33.3" height="13" rx="6.5" fill="{LIT}"/>
  <rect x="68.3" y="84.8" width="20.8" height="13" rx="6.5" fill="{TEXT}" fill-opacity=".25"/>
</svg>
'''

# 16 px, one colour: the same silhouette with the text bars cut out of the
# front card.
SYMBOLIC = '''<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">
  <rect x="4" y="1" width="8" height="2" rx="1" fill="#222222" fill-opacity=".45"/>
  <rect x="2.5" y="3" width="11" height="2" rx="1" fill="#222222" fill-opacity=".7"/>
  <path fill="#222222" fill-rule="evenodd" d="M3 5.5h10a2 2 0 0 1 2 2v5.5a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V7.5a2 2 0 0 1 2-2zM4 8h6.5v1.75H4zm0 3h4v1.75H4z"/>
</svg>
'''

if __name__ == '__main__':
    scalable = HERE / 'hicolor/scalable/apps' / (APP_ID + '.svg')
    symbolic = HERE / 'hicolor/symbolic/apps' / (APP_ID + '-symbolic.svg')
    png = HERE / (APP_ID + '.png')
    for path, text in ((scalable, COLOUR), (symbolic, SYMBOLIC)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(['rsvg-convert', '-w', '256', '-h', '256', '-o', str(png), str(scalable)], check=True)
    print('wrote', scalable, symbolic, png, sep='\n  ')

#!/usr/bin/env python3
from __future__ import annotations
import re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
LINK=re.compile(r'(?<!!)\[[^\]]+\]\(([^)]+)\)')
errors=[]
for path in [ROOT/'README.md', *sorted((ROOT/'docs').glob('*.md'))]:
    text=path.read_text(encoding='utf-8')
    for target in LINK.findall(text):
        target=target.strip().split('#',1)[0]
        if not target or target.startswith(('http://','https://','mailto:','sandbox:')):
            continue
        resolved=(path.parent/target).resolve()
        if ROOT.resolve() not in resolved.parents and resolved != ROOT.resolve():
            errors.append(f'{path.relative_to(ROOT)}: enlace fuera del repositorio: {target}')
        elif not resolved.exists():
            errors.append(f'{path.relative_to(ROOT)}: enlace inexistente: {target}')
if errors:
    raise SystemExit('\n'.join(errors))
print('Enlaces locales de documentación: correctos')

"""Write one deliberate fault per new scratch tree. Refuse stale anchors."""
import shutil
import sys
from pathlib import Path

source, root = map(Path,sys.argv[1:])
assert root.resolve() != source.resolve() and source.resolve() not in root.resolve().parents
faults = [
    ('wren','validation.py','parts.append((1, int(item)))','parts.append((-1, int(item)))'),
    ('heron','validation.py','".dev", "a", "b", "rc"','".dev", "a", "rc", "b"'),
    ('crane','validation.py','enumerate("~ ABC','enumerate(" ~ABC'),
    ('shared','fleet.py','groups[p, target, d if p[0] == "plain" else ""]','groups[p, target, d]'),
    ('plain','fleet.py','groups[p, target, d if p[0] == "plain" else ""]','groups[p, target, ""]'),
]
for name, filename, original, changed in faults:
    data = (source/filename).read_text()
    assert data.count(original)==1, (name,'review changed source')
    tree = root/name
    shutil.copytree(source,tree,ignore=shutil.ignore_patterns('*.db*','__pycache__'))
    (tree/filename).write_text(data.replace(original,changed))
    print(name,tree)

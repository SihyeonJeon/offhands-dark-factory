"""Write isolated copies, changing one behavior per copy."""
import shutil
import sys
from pathlib import Path

source,root=map(Path,sys.argv[1:])
assert not root.resolve().is_relative_to(source.resolve())
faults=[
    ('late-window','fleet.py','self.day-14','self.day-13'),
    ('known-scan','history.py','if known is not None and known < self.day:', 'if False:'),
    ('known-flag','history.py','self.discovered[aid] <= known\n', 'self.discovered[aid] <= self.day\n'),
    ('fixed-deadline','fleet.py','deadline(opened, a["severity"])',
     '(previous[1] if previous else deadline(opened, a["severity"]))'),
    ('shortened','fleet.py','max(b["until"], spans[-1][1] if spans else day)','b["until"]'),
    ('accepted-overdue','fleet.py','overdue=until is None and day > due','overdue=day > due'),
    ('withdrawn','fleet.py','a["withdrawn_day"] is None and affected','affected'),
]
for name,file,old,new in faults:
    data=(source/file).read_text()
    assert data.count(old)==1,(name,'source anchor changed')
    data=data.replace(old,new)
    compile(data,file,'exec')
    dest=root/name
    shutil.copytree(source,dest,ignore=shutil.ignore_patterns('*.db*','__pycache__'))
    (dest/file).write_text(data)
    print(name,dest)

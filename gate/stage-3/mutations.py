"""Produce independent scratch copies only. Verify source anchors."""
import shutil
import sys
from pathlib import Path

source,root=map(Path,sys.argv[1:])
assert not root.resolve().is_relative_to(source.resolve())
mark='            self.planned.add(day)'
faults=[
    ('root-self','history.py','paths[node].append(top[1])',
     'if node != top: paths[node].append(top[1])'),
    ('one-hop','history.py','stack.extend(edges[node])',
     'if node == top: stack.extend(edges[node])'),
    ('nonroot','history.py','for top in sorted(tops):','for top in sorted(running):'),
]
# Remove one endpoint of joint moves after planning, or discard joint sets entirely.
for name,keep in [('incoming','not outgoing'),('outgoing','outgoing'),('joint','False')]:
    replacement='''            if upgrades:
                per_dep = defaultdict(list)
                for u in upgrades:
                    per_dep[u["deployment_id"]].append(u)
                upgrades = []
                for group in per_dep.values():
                    for move in group:
                        p = package(move)
                        outgoing = self.needs[p, version(p[0], move["version"])]
                        if len(group) == 1 or (KEEP):
                            upgrades.append(move)
'''.replace('KEEP',keep)+mark
    faults.append((name,'fleet.py',mark,replacement))
for name,file,old,new in faults:
    data=(source/file).read_text()
    assert data.count(old)==1,(name,'source changed')
    dest=root/name
    shutil.copytree(source,dest,ignore=shutil.ignore_patterns('*.db*','__pycache__'))
    data=data.replace(old,new)
    compile(data,file,'exec')
    (dest/file).write_text(data)
    print(name,dest)

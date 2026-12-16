"""Targeted HTTP controls for the five faults, separate from suite detection rates."""
import sys
from checks import Fleet

f=Fleet(sys.argv[1])
for eco,low,high in [('wren','1.0.0-z','1.0.0-1'),('heron','1b1','1rc1'),
                     ('crane','1~rc','1'),('heron','1','2'),('plain','1.0.0','2.0.0')]:
    f.reset(3)
    pkg = dict(ecosystem=eco, package='p')
    for v in (low,high):
        f.call('/releases','feed',dict(day=0,version=v,**pkg),201)
    f.call('/advisories','feed',dict(day=0,advisory_id='a',severity=90,likelihood=10,
            ranges=[dict(introduced=None,fixed=high)],**pkg),201)
    for i in range(3):
        f.call(f'/deployments/d{i:03}/scans','scanner',
               dict(day=0,packages=[dict(version=low,**pkg)]))
    assert f.call('/summary','ops').json()['open_exposures']==3, (eco,low,high,'order')
    upgrades=f.call('/plans','ops',dict(day=0,slots=2),201).json()['plan']['upgrades']
    assert len(upgrades)==(2 if eco=='plain' else 3), (eco,len(upgrades),'slot accounting')
print('order and slot controls passed')

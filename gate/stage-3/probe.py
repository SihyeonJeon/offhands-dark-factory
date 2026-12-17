"""Direct HTTP controls. Each test resets a disposable instance."""
import sys
from pathlib import Path
import world_3 as w
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'stage-2'))
from checks import Fleet

def install(f,rows,running):
    f.reset()
    for row in rows:
        f.call('/releases','feed',row,201)
    f.call('/advisories','feed',dict(day=0,ecosystem='wren',package='lib',advisory_id='a',
        severity=92,likelihood=500,ranges=[dict(introduced=None,fixed='1.1.0')]),201)
    scan(f,running,0)

def scan(f,running,day):
    packages=[dict(ecosystem='wren',package=k,version='1.0.0+b') for k in running]
    f.call('/deployments/d000/scans','scanner',dict(day=day,packages=packages))

def via(f):
    # Two roots reach a cycle through a diamond. One edge does not hold.
    graph={'lib':['mid'],'mid':['lib'],'alpha':['mid','lib'],'root':['alpha'],
           'zulu':['mid'],'unrelated':['missing']}
    rows=[dict(ecosystem='wren',package=k,version='1.0.0',day=0,
               requires=[dict(package=v,range=dict(introduced='2.0.0' if k=='zulu' else None,
                                                  fixed=None)) for v in edges])
          for k,edges in graph.items()]
    install(f,rows,graph)
    scan(f,['lib','mid'],1)
    scan(f,['lib'],2)
    for day,want in [(0,['root','zulu']),(1,[]),(2,['lib'])]:
        row=f.call('/exposures?as_of='+str(day),'ops').json()['exposures'][0]
        assert row['via']==want and row['opened_day']==0,(day,row['via'],want)

def legality(f):
    rows=w.bundle_releases(0,'lib','api','worker')
    install(f,rows,['lib','api','worker'])
    # With two slots no nonempty subset is legal. With three the only joint fix is forced.
    for day,slots in enumerate([2,3]):
        plan=f.call('/plans','ops',dict(day=day,slots=slots),201).json()['plan']
        moves=plan['upgrades']
        want={} if slots==2 else {'lib':'1.1.0','api':'2.0.0','worker':'2.0.0'}
        assert len(moves)==len(want),(slots,moves)
        for u in moves:
            assert u['deployment_id']=='d000' and u['ecosystem']=='wren'
            assert w.same('wren',u['version'],want.pop(u['package'])),(slots,moves)
        assert not want
    # Outgoing requirement on an absent package disallows a tempting newer closer.
    rows=[dict(ecosystem='wren',package='lib',version=v,day=0,requires=needs)
          for v,needs in [('1.0.0',[]),('1.1.0',[]),
          ('2.0.0',[dict(package='missing',range=dict(introduced=None,fixed=None))])]]
    install(f,rows,['lib'])
    move=f.call('/plans','ops',dict(day=0,slots=1),201).json()['plan']['upgrades']
    assert len(move)==1 and w.same('wren',move[0]['version'],'1.1.0'),move

if __name__=='__main__':
    f=Fleet(sys.argv[1])
    via(f)
    print('via and history passed',flush=True)
    if '--via-only' not in sys.argv:
        legality(f)
        print('dependency controls passed')

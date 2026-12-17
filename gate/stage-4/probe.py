"""Exercise moments and knowledge using a disposable Stage 4 service."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'stage-2'))
from checks import Fleet

pair=dict(deployment_id='d000',advisory_id='a')
scan='/deployments/d000/scans'
ad='/advisories/a/'
pkg=dict(package='p',version='1.0.0')
ranges=[dict(introduced=None,fixed='2.0.0')]

def populate(f):
    f.reset()
    records=[
        ('/releases','feed',dict(day=0,**pkg),201),
        ('/releases','feed',dict(day=0,package='p',version='2.0.0'),201),
        ('/advisories','feed',dict(day=0,package='p',advisory_id='a',severity=50,
                                   ranges=ranges,likelihood=100),201),
        (scan,'scanner',dict(day=0,packages=[pkg]),200)]
    return records,replay(f,records)

def replay(f,records):
    return [f.call(*r,key=f'original-{i}').content for i,r in enumerate(records)]

def check(f,day,opened,due=None,flag=False,until=None,known=None):
    params=f'?as_of={day}'+('' if known is None else f'&known={known}')
    rows=f.call('/exposures'+params,'ops').json()['exposures']
    summary=f.call('/summary'+params,'ops').json()
    present=opened is not None
    assert len(rows)==int(present),(params,rows,opened)
    late=present and until is None and day>due
    if present:
        want=dict(**pair,opened_day=opened,fix_by=due,exploited=flag,
                  accepted_until=until,overdue=late,via=['p'])
        assert all(rows[0][k]==v for k,v in want.items()),(params,rows,want)
    risk=0 if not present or until is not None else 3*(50 if day<2 else 95)*(10 if flag else 1)*(5 if late else 1)
    expected=dict(day=day,open_exposures=int(present),overdue=int(late),
                  exploited_open=int(present and flag),risk=risk)
    assert all(summary[k]==v for k,v in expected.items()),(params,summary,expected)

def verify(f):
    check(f,0,0,90)
    check(f,1,0,90,True)
    check(f,1,0,90,False,known=13)
    check(f,2,0,7,True)
    check(f,5,0,7,False,11,13)
    check(f,5,None,known=14)
    check(f,6,6,13,True,11)
    check(f,8,8,15,True,11)
    check(f,11,8,15,True,11)
    check(f,12,8,15,True)
    check(f,16,8,15,True)
    check(f,17,None)
    for params in ('known=12','as_of=12&known=11','as_of=1&known=18'):
        for path in ('/summary','/exposures'):
            f.call(path+'?'+params,'ops',status=422)

def run(f):
    records,answers=populate(f)
    f.call(ad+'amendments','feed',dict(day=2,severity=95),200)
    a=f.call(ad+'amendments','feed',dict(day=2,ranges=ranges),200).json()['advisory']
    assert (a['amended_day'],a['severity'],a['withdrawn_day'])==(2,95,None)
    for day,end,role in [(3,11,'team'),(4,9,'ops')]:
        f.call('/acceptances',role,dict(day=day,until=end,**pair),201)
    f.call(scan,'scanner',dict(day=10,packages=[pkg]))
    check(f,10,0,7,False,11)
    f.call(ad+'exploited','feed',dict(day=14,since=1))
    f.call(scan,'scanner',dict(day=0,packages=[pkg]))
    for day,packages in [(5,[]),(6,[pkg]),(8,[]),(8,[pkg])]:
        f.call(scan,'scanner',dict(day=day,packages=packages))
    assert f.call('/deployments/d000','ops').json()['deployment']['last_scan_day']==10
    for day in (15,16):
        plan=f.call('/plans','ops',dict(day=day,slots=1),201).json()['plan']
        assert len(plan['upgrades'])==1,plan
    assert replay(f,records)==answers
    r=f.call(scan,'scanner',dict(day=0,packages=[]),409)
    assert r.json()['error']['code']=='stale_time'
    f.call(ad+'withdrawal','feed',dict(day=17))
    assert f.call(ad+'exploited','feed',dict(day=17),409).json()['error']['code']=='withdrawn'
    verify(f)
    doc=f.call('/_test/export').json()
    f.reset()
    f.call('/_test/import',body=doc,status=204)
    verify(f)
    assert replay(f,records)==answers
    print('moments, known prefixes, risk, failure retry and native round trip passed')

if __name__=='__main__':
    run(Fleet(sys.argv[1]))

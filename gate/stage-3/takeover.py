"""Disposable Stage 2 and Stage 3 URLs. R220–222."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'stage-2'))
from checks import Fleet

def source(old):
    old.reset()
    pkg=dict(ecosystem='heron',package='p')
    records=[
        ('/releases','feed',dict(day=0,version='1.0',**pkg),201),
        ('/releases','feed',dict(day=0,version='2',**pkg),201),
        ('/deployments/d000/scans','scanner',dict(day=1,packages=[dict(version='1.0.0',**pkg)]),200),
        ('/advisories','feed',dict(day=2,advisory_id='a',severity=91,likelihood=100,
                                  ranges=[dict(introduced=None,fixed='2')],**pkg),201),
        ('/yanks','feed',dict(day=3,version='2.0',**pkg),200),
        ('/freezes','team',{'deployment_id':'d000','day':4,'from':6,'until':12},201),
        ('/plans','ops',dict(day=5,slots=1),201),
        ('/releases','feed',dict(day=70,version='1',**pkg),409)]
    replies=replay(old,records)
    assert old.call('/summary','ops').json()['day']==5
    return old.call('/_test/export').json(),records,replies

def replay(f,records):
    return [f.call(*row,key=f'before-{i}').content for i,row in enumerate(records)]

def floor(f):
    for path in ('/summary','/exposures','/deployments/d000'):
        error=f.call(path+'?as_of=4','ops',status=422).json()
        assert error['error']['code']=='validation_failed'
        r=f.call(path+'?as_of=5','ops').json()
        if path=='/summary':
            assert r['day']==5 and r['risk']==273 and r['open_exposures']==1
        elif path=='/exposures':
            row=r['exposures'][0]
            assert row['ecosystem']=='heron' and row['via']==['p'] and row['version']=='1.0.0'
        else:
            assert r['deployment']['last_scan_day']==1

def main():
    old,new=map(Fleet,sys.argv[1:])
    doc,records,prior=source(old)
    new.reset()
    new.tokens=old.tokens
    new.call('/_test/import',body=doc,status=204)
    floor(new)
    assert replay(new,records)==prior
    new.call('/releases','feed',dict(day=6,ecosystem='heron',package='p',version='3'),201)
    assert not new.call('/plans','ops',dict(day=6,slots=1),201).json()['plan']['upgrades']
    target=new.call('/plans','ops',dict(day=13,slots=1),201).json()['plan']['upgrades'][0]['version']
    from world_3 import same
    assert same('heron',target,'3')
    assert new.call('/summary?as_of=10','ops').json()['risk']==1365
    doc=new.call('/_test/export').json()
    new.reset()
    new.call('/_test/import',body=doc,status=204)
    floor(new)
    assert replay(new,records)==prior
    assert new.call('/summary','ops').json()['day']==13
    print('8 replies replayed twice, history floor 5 persisted, future bounds ignored, freeze and yank retained')

if __name__=='__main__':
    main()

"""Disposable old/new URLs. Optional S2 source demonstrates distinct inherited floors."""
import argparse
import itertools
import subprocess
import time
import httpx
from probe import Fleet, populate, replay, scan, pkg

def require_floor(f,start):
    for path in ['/exposures','/summary']:
        f.call(path+f'?as_of={start}','ops')
        f.call(path+f'?as_of={start}&known=5','ops')
        f.call(path+f'?as_of={start}&known=4','ops',status=422)
        if start:
            f.call(path+'?as_of=1&known=5','ops',status=422)
    f.call('/deployments/d000?as_of='+str(start),'ops')
    r=f.call(scan,'scanner',dict(day=4,packages=[]),409)
    assert r.json()['error']['code']=='stale_time'

def transfer(old,new,source,restart):
    origin=source or old
    old.seq=itertools.count(100)
    new.seq=itertools.count(200)
    records,answers=populate(origin)
    if source:
        source.call('/plans','ops',dict(day=2,slots=1),201)
        old.reset()
        old.tokens=source.tokens
        old.call('/_test/import',body=source.call('/_test/export').json(),status=204)
    start=2 if source else 0
    old.call('/freezes','team',{'deployment_id':'d000','day':4,'from':6,'until':12},201)
    old.call('/plans','ops',dict(day=5,slots=1),201)
    old.call('/releases','feed',dict(day=70,**pkg),409)
    new.reset()
    new.tokens=old.tokens
    new.call('/_test/import',body=old.call('/_test/export').json(),status=204)
    require_floor(new,start)
    assert replay(new,records)==answers
    row=new.call('/exposures?as_of=5&known=5','ops').json()['exposures'][0]
    assert row['accepted_until'] is None and row['via']==['p']
    a=new.call('/advisories/a','ops').json()['advisory']
    assert a['amended_day'] is None and a['withdrawn_day'] is None
    new.call('/plans','ops',dict(day=6,slots=1),201)
    new.call(scan,'scanner',dict(day=5,packages=[]))
    assert not new.call('/exposures?as_of=5','ops').json()['exposures']
    assert new.call('/exposures?as_of=5&known=5','ops').json()['exposures']==[row]
    doc=new.call('/_test/export').json()
    new.reset()
    new.call('/_test/import',body=doc,status=204)
    if restart:
        subprocess.run(restart,shell=True,check=True)
        for _ in range(100):
            try:
                if new.client.get('/health').status_code==200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.1)
        else:
            raise TimeoutError('restart')
    require_floor(new,start)
    assert replay(new,records)==answers
    assert new.call('/exposures?as_of=5&known=5','ops').json()['exposures']==[row]
    assert not new.call('/exposures?as_of=5','ops').json()['exposures']
    print('as_of floor',start,'scan/known floor 5, exact replies and round trip passed')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('old')
    p.add_argument('new')
    p.add_argument('--stage2')
    p.add_argument('--restart-cmd')
    args=p.parse_args()
    for source in [None]+([Fleet(args.stage2)] if args.stage2 else []):
        transfer(Fleet(args.old),Fleet(args.new),source,args.restart_cmd)

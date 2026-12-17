"""Paired Stage 3 policy runs, current and historical observations."""
import argparse
import concurrent.futures
import hashlib
import http.client
import urllib.parse
import json
from pathlib import Path
import threading
import time

import held
import world_3 as w

def cases(size):
    for profile, seed in zip(w.PROFILES,(713,2041,9077),strict=True):
        if size in ('normal','both'):
            yield profile,seed,{}
        if size in ('largest','both'):
            yield profile,seed+31,w.largest(profile)
        if size=='smoke':
            yield profile,37,dict(teams=2,deployments=12,packages=12,advisories=16,days=8)

def expected(m,day):
    rows=m.rows_at(day)
    return dict(day=day,open_exposures=len(rows),
                overdue=sum(e['overdue'] for e in rows),
                exploited_open=sum(e['exploited'] for e in rows),
                risk=m.risk(day,[(e['deployment_id'],e['advisory_id'],e['fix_by']) for e in rows],
                            flags={e['advisory_id']:e['exploited'] for e in rows}))

def history(m):
    # world_3.audit also checks every deployment and all exposure pages on sampled days.
    for day in range(m.day):
        want=expected(m,day)
        got=m.service.get('/summary',m.ops,as_of=day)
        assert all(got.get(k)==v for k,v in want.items()), ('summary',day)
    origin=urllib.parse.urlsplit(str(m.service.client.base_url))
    assert origin.scheme=="http"
    deployments=sorted(m.deployments)
    for kind in ('summary','exposures','deployment'):
        barrier=threading.Barrier(50,timeout=15)
        def read(i):
            day=(i*(m.day-1))//49
            dep=deployments[(i*31)%len(deployments)]
            path='/'+kind if kind!='deployment' else '/deployments/'+dep
            params=dict(as_of=day)
            if kind=='exposures':
                params.update(limit=500)
            conn=http.client.HTTPConnection(origin.hostname,origin.port,timeout=5)
            path+='?'+urllib.parse.urlencode(params)
            barrier.wait()
            start=time.monotonic()
            try:
                conn.request('GET',path,headers={'Authorization':'Bearer '+m.ops})
                response=conn.getresponse()
                raw=response.read()
                elapsed=time.monotonic()-start
                assert response.status==200,(path,day,response.status)
                return day,dep,elapsed,raw
            finally:
                conn.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
            batch=list(pool.map(read,range(50)))
        for day,dep,elapsed,r in batch:
            if kind=='summary':
                want=expected(m,day)
            elif kind=='deployment':
                want={'deployment':m.deployment_at(dep,day)}
            else:
                rows=m.rows_at(day)
                want=dict(exposures=rows[:500],has_more=len(rows)>500)
            assert w.world_1.named(json.loads(r),want)==want,(kind,day,dep)
        peak=max(row[2] for row in batch)
        print('as_of',kind,'50 concurrent',round(peak,4),flush=True)
        assert peak<1,(kind,peak)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('url')
    p.add_argument('policy',choices=['baseline','default'])
    p.add_argument('reference',type=Path)
    p.add_argument('--size',choices=['normal','largest','both','smoke'],default='both')
    p.add_argument('--profile',choices=w.PROFILES)
    p.add_argument('--all-days',action='store_true')
    p.add_argument('--generate-only',action='store_true')
    args=p.parse_args()
    for profile,seed,sizes in cases(args.size):
        if args.profile and profile!=args.profile:
            continue
        quarter=w.make_quarter(seed,profile=profile,**sizes)
        digest=hashlib.sha256(json.dumps(quarter,sort_keys=True).encode()).hexdigest()
        ref=args.reference/f'{profile}-{seed}.json'
        if args.generate_only:
            print(profile,seed,len(quarter['days']),digest[:12])
            continue
        if args.policy=='default':
            recorded=json.loads(ref.read_text())
            assert recorded['digest']==digest,'different workloads'
        service=w.Http(args.url)
        try:
            model=w.World(quarter,service,3)
            result=model.play()
            assert result.days==len(quarter['days'])
            w.audit(model,days='all' if args.all_days or args.size=='smoke' else None)
            assert service.slowest<1,service.slowest
            if args.policy=='default':
                history(model)
            base=result.loss if args.policy=='baseline' else recorded['loss']
            row=dict(profile=profile,seed=seed,digest=digest,days=result.days,policy=args.policy,
                     loss=result.loss,baseline=base,score=held.quarter_score(result.loss,base) if base else None,
                     world_calls=service.calls,world_slowest=service.slowest,audit=True)
            print(json.dumps(row),flush=True)
            if args.policy=='baseline':
                ref.parent.mkdir(exist_ok=True,parents=True)
                with ref.open('x') as stream:
                    json.dump(row,stream)
        finally:
            service.close()

if __name__=='__main__':
    main()

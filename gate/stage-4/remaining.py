import os,sys,time,threading,http.client,json,subprocess,tempfile,concurrent.futures,collections
from random import Random
import httpx
from gate4_gc import measure
encode=lambda data: json.dumps(data).encode()
client=httpx.Client(base_url="http://127.0.0.1:18484",timeout=15)
rng=Random(11)
teams=[dict(team_id=f't{i}',token=f'own{i}') for i in range(20)]
deps=[dict(deployment_id=f'd{i}',team_id=f't{i%20}',criticality=i%5+1,windows=list(range(7))) for i in range(300)]
reset=dict(teams=teams,deployments=deps,feed_token='f',scanner_token='s',ops_token='o')
count=0
def issue(path,data,token='f'):
 global count
 count+=1
 t=time.monotonic()
 r=client.post(path,json=data,headers={'Authorization':'Bearer '+token,'Idempotency-Key':str(count)})
 end=time.monotonic()
 raw,net,spans=measure(t,end,'POST',path,dict(call=count,status=r.status_code,save=int(r.headers['X-Save-Ns'])/1e9),force=path.startswith('/_test/'))
 assert r.status_code in (200,201,204),(r.status_code,path)
 assert net<(10 if path in ('/_test/reset','/_test/import') else 1),(path,count,raw,net)
if True:
 def burst(label,path,token='o',body=None,expected=200):
  barrier=threading.Barrier(50)
  def call(i):
   data=body(i) if callable(body) else body
   data=encode(data) if isinstance(data,dict) else data
   c=http.client.HTTPConnection('127.0.0.1',18484,timeout=90)
   headers={'Authorization':'Bearer '+token,'Idempotency-Key':label+str(i)}
   barrier.wait()
   t=time.monotonic()
   c.request('POST' if data else 'GET',path.format(i=i),data,headers)
   r=c.getresponse()
   raw=r.read()
   end=time.monotonic()
   c.close()
   return r.status,end-t,len(raw),t,end,int(r.getheader('X-Save-Ns'))/1e9
  with concurrent.futures.ThreadPoolExecutor(50) as pool:
   rows=list(pool.map(call,range(50)))
  adjusted=[measure(start,end,'GET' if body is None else 'POST',path.format(i=i),
                  dict(status=status,label=label,index=i,save=save),force=True)[1]
            for i,(status,_,_,start,end,save) in enumerate(rows)]
  print('adjusted peak',label,max(adjusted),'top5',sorted(adjusted,reverse=True)[:5])
  rows=[row[:3] for row in rows]
  print(label,collections.Counter(s for s,t,l in rows),round(1000*max(t for s,t,l in rows),2),'ms',max(l for s,t,l in rows),'B',flush=True)
  print('top5',label,sorted([(row[1],i,row[0]) for i,row in enumerate(rows)],reverse=True)[:5])
  if max(adjusted)>.8:print('HEADROOM',label)
  if label=='plan':
   print('created',[(t,l) for s,t,l in rows if s==201])
   assert sorted(s for s,t,l in rows)==[201]+[409]*49
  else:
   assert all(s==expected for s,t,l in rows),label
 burst('pastDeployment','/deployments/d{i}?as_of={i}')
 burst('pastExposures','/exposures?limit=500&as_of={i}')
 burst('health','/health')
 burst('summary','/summary')
 burst('exposures','/exposures?limit=500')
 burst('empty','/exposures?limit=500&ecosystem=crane')
 burst('deployment','/deployments/d{i}')
 burst('advisory','/advisories/a{i}')
 burst('plan','/plans','o',dict(day=179,slots=1000))
 burst('lateFlag','/advisories/a{i}/exploited','f',dict(day=179,since=160))
 burst('accept','/acceptances','o',lambda i:dict(day=179,deployment_id=f'd{i}',advisory_id=f'a{i}',until=185),201)
 burst('amend','/advisories/a{i}/amendments','f',dict(day=179,severity=100))
 burst('corrected','/summary?as_of=170&known=179')
 burst('before','/summary?as_of=170&known=178')
 burst('withdraw','/advisories/a{i}/withdrawal','f',dict(day=179))

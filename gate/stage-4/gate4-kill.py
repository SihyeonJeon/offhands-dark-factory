import sys,json,threading,time,concurrent.futures,subprocess,httpx,zlib,base64
sys.path.insert(0,sys.argv[1])
from probe import Fleet
url=sys.argv[2]
f=Fleet(url)
f.reset(300)
ack={}
stop=threading.Event()
killing=threading.Event()
def send(c,i):
    b=dict(day=0,advisory_id=f'a{i}',package='p',severity=42,likelihood=91,ranges=[dict(introduced=None,fixed='2.0.0')])
    r=c.post('/advisories',json=b,headers={'Authorization':'Bearer '+f.tokens['feed'],'Idempotency-Key':f'k{i}'})
    assert r.status_code==201,(i,r.status_code)
    return b,r.status_code,r.content
def worker(i):
    while i<600 and not stop.is_set():
        try:ack[i]=send(f.client,i)
        except httpx.TransportError:
            assert killing.is_set()
            break
        i+=32
with concurrent.futures.ThreadPoolExecutor(32) as pool:
    jobs=[pool.submit(worker,i) for i in range(32)]
    deadline=time.monotonic()+8
    while len(ack)<100 and time.monotonic()<deadline:time.sleep(.001)
    print('before kill',len(ack),'active',sum(j.running() for j in jobs),flush=True)
    assert 100<=len(ack)<600 and any(j.running() for j in jobs)
    killing.set()
    kill=subprocess.Popen(['docker','kill','-s','KILL','gate4-default'])
    assert kill.wait()==0
    stop.set()
    for j in jobs:
        j.result()
assert len(ack)<600
subprocess.run(['docker','start','gate4-default'],check=True)
f.client.close()
f.client=httpx.Client(base_url=url,timeout=10)
for i in range(100):
    try:
        if f.client.get('/health').status_code==200:break
    except httpx.TransportError:time.sleep(.05)
doc=f.call('/_test/export').json()
rows=[json.loads(x) for x in zlib.decompress(base64.b64decode(doc['stage4'])).splitlines()][1:]
stored={row[1]:row[3:] for row in rows}
for i,(b,status,response) in ack.items():
    assert stored[f'k{i}']==[b,status,json.loads(response)]
    assert f.call(f'/advisories/a{i}','ops').status_code==200
for i,old in ack.items():assert send(f.client,i)==old
print('acknowledged, journal, state and exact replay',len(ack),len(rows),len(ack),len(ack))

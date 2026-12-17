import concurrent.futures,threading,subprocess,time,base64,json,zlib,httpx
url='http://127.0.0.1:18484'
name='gate4-dense3'
c=httpx.Client(base_url=url,timeout=15)
def rows():
    r=c.get('/_test/export')
    assert r.status_code==200
    return zlib.decompress(base64.b64decode(r.json()['stage4'])).splitlines()
def write(i):
    r=c.post('/deployments/d0/changes',headers={'Authorization':'Bearer o','Idempotency-Key':f'kill{i}'},json={'day':179,'criticality':1+i%5})
    assert r.status_code==200,r.status_code
    return r.content
before=rows()
ack={}
killing=threading.Event()
def worker(i):
    while i<2000:
        try:ack[i]=write(i)
        except httpx.TransportError:
            assert killing.is_set()
            return
        i+=32
with concurrent.futures.ThreadPoolExecutor(32) as pool:
    jobs=[pool.submit(worker,i) for i in range(32)]
    deadline=time.monotonic()+10
    while len(ack)<150 and time.monotonic()<deadline:time.sleep(.001)
    print('prefix',len(before),'ack so far',len(ack),'active',sum(j.running() for j in jobs))
    assert 150<=len(ack)<2000 and any(j.running() for j in jobs)
    killing.set()
    subprocess.run(['docker','kill','-s','KILL',name],check=True)
    for j in jobs:j.result()
c.close()
start=time.monotonic()
subprocess.run(['docker','start',name],check=True)
c=httpx.Client(base_url=url,timeout=60)
while time.monotonic()-start<60:
    try:
        if c.get('/health').status_code==200:break
    except httpx.TransportError:time.sleep(.05)
elapsed=time.monotonic()-start
print('health',elapsed)
assert elapsed<60
after=rows()
assert before==after[:len(before)]
extra=[json.loads(x) for x in after[len(before):]]
stored={key:(status,result) for _,key,_,_,status,result in extra}
for i,payload in ack.items():assert stored[f'kill{i}']==(200,json.loads(payload))
r=c.get('/deployments/d0',headers={'Authorization':'Bearer o'})
assert r.json()['deployment']==extra[-1][-1]['deployment']
for i,payload in ack.items():assert write(i)==payload
print('prefix unchanged',len(before),'stored',len(stored),'ack replayed',len(ack))

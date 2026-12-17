import sys,time,threading,os
sys.path.insert(0,'/app')
import server as s
local=threading.local()
save=s.Service.save
def timed(*a,**kw):
    start=time.monotonic_ns()
    try: return save(*a,**kw)
    finally: local.ns=time.monotonic_ns()-start
s.Service.save=timed
send=s.Handler.send_response
def report(self,*a,**kw):
    send(self,*a,**kw)
    self.send_header('X-Save-Ns',str(getattr(local,'ns',0)))
    local.ns=0
s.Handler.send_response=report
s.service=s.Service()
s.ThreadingHTTPServer.request_queue_size=128
s.ThreadingHTTPServer(('0.0.0.0',8080),s.Handler).serve_forever()

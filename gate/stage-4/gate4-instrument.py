"""Diagnostic driver. Keep raw and GC-adjusted peaks separately. No retries."""
import sys
import time
import json
import gate4_gc
sys.path.insert(0,sys.argv.pop(1))
import quarters

class Timed(quarters.w.Http):
    def __init__(self, url):
        # Keep the connection open to measure an overrun to completion.
        super().__init__(url,limit=10)
        self.high=0
        self.plans=[]
        self.raw_peak=0
        self.stats={k:[] for k in ('accept','late','known','normal')}

    def reset(self, body):
        start=time.monotonic()
        try:
            return super().reset(body)
        finally:
            gate4_gc.measure(start,time.monotonic(),'POST','/_test/reset',force=True)

    def observe_batch(self,start,end,path,status):
        raw,net,spans=gate4_gc.measure(start,end,'GET',path,dict(status=status,batch=True),force=True)
        return net

    def _timed(self,method,path,**kw):
        body=kw.get('json',{})
        day=body.get('day',0)
        params=kw.get('params',{})
        category=('accept' if path=='/acceptances' else
                  'late' if path.endswith('/scans') and day<self.high else
                  'known' if 'known' in params else 'normal')
        index=self.calls+1
        details=dict(call=index,day=day,high=self.high,query=params)
        if category=='accept' or path=='/plans':
            details['body']=body
        peak=self.slowest
        response=None
        start=time.monotonic()
        try:
            response=super()._timed(method,path,**kw)
            return response
        finally:
            end=time.monotonic()
            status=response.status_code if response is not None else None
            details['status']=status
            details['save']=int(response.headers['X-Save-Ns'])/1e9 if response is not None else None
            raw,net,spans=gate4_gc.measure(start,end,method,path,details,
                force=(index in (25871,25879,23186,5532,3905) or response is None or path=='/plans' or
                       (path=='/deployments/d086/scans' and day==69) or
                       (category=='accept' and (day,body.get('deployment_id')) in
                        {(47,'d001'),(163,'d262'),(115,'d084'),(116,'d234'),(102,'d061'),(51,'d065')})))
            self.raw_peak=max(self.raw_peak,raw)
            self.slowest=max(peak,net)
            if path=='/plans':
                self.plans.append((raw,day))
            if status in (200,201):
                self.high=max(self.high,day)
            # Retain only the five largest by each metric to limit driver allocation.
            top=self.stats[category]
            if len(top)<10 or raw>=min(r[0] for r in top) or net>=min(r[1] for r in top):
                top.append((raw,net,index,path,details,spans))
                if len(top)>10:
                    keep={r[2]:r for col in (0,1) for r in sorted(top,key=lambda x:-x[col])[:5]}
                    top[:]=keep.values()

    def close(self):
        print('peaks',json.dumps(dict(raw=self.raw_peak,adjusted=self.slowest,
              categories=self.stats)),flush=True)
        super().close()

quarters.Measured=Timed
quarters.main()

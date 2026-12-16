"""Requires two disposable URLs. Compare pre-export replies including refusals."""
import sys
from checks import Fleet

old, new = map(Fleet, sys.argv[1:])
old.reset()
new.reset()
new.tokens = old.tokens
pkg = dict(package='p', version='1.0.0')
writes = [
    ('/releases','feed',dict(day=0, **pkg),201),
    ('/releases','feed',dict(day=0, **pkg),409),
    ('/deployments/d000/scans','scanner',dict(day=1,packages=[pkg]),200),
    ('/advisories','feed',dict(day=1,package='p',advisory_id='a',severity=90,likelihood=500,
                              ranges=[dict(introduced=None,fixed='2.0.0')]),201),
    ('/advisories/a/exploited','feed',dict(day=2),200),
    ('/deployments/d000/changes','ops',dict(day=2,criticality=5),200),
    ('/releases','feed',dict(day=3,package='p',version='2.0.0'),201),
    ('/plans','ops',dict(day=4,slots=1),201)]
def replay(f):
    return [f.call(*request,key=f'legacy-{i}').content for i,request in enumerate(writes)]
prior = replay(old)
doc = old.call('/_test/export').json()
new.call('/_test/import',body=doc,status=204)
summary = old.call('/summary','ops').json()
assert new.call('/summary','ops').json() == summary
assert replay(new) == prior
assert new.call('/summary','ops').json() == summary
row = new.call('/exposures','ops').json()['exposures'][0]
assert row['ecosystem']=='plain' and row['fix_by']==8 and row['exploited']
assert new.call('/deployments/d000','ops').json()['deployment']['packages']==[dict(ecosystem='plain',**pkg)]
new.call('/releases','feed',dict(day=5,ecosystem='heron',package='p',version='1'),201)
assert replay(new) == prior
assert new.call('/summary','ops').json()['day']==5
print('R128 passed: eight statuses and exact bodies replayed twice, current plain records, continued day 5')

"""HTTP fixtures for disposable test instances. Never print auth data."""
import itertools
import secrets
import httpx

class Fleet:
    def __init__(self, url):
        self.client = httpx.Client(base_url=url, timeout=10)
        self.tokens = {r: secrets.token_hex(16) for r in ('feed', 'ops', 'scanner', 'team')}
        self.seq = itertools.count()

    def call(self, path, role=None, body=None, status=200, key=None):
        headers = {}
        if role:
            headers['Authorization'] = 'Bearer ' + self.tokens[role]
            headers['Idempotency-Key'] = key or f'probe-{next(self.seq)}'
        r = self.client.request('GET' if body is None else 'POST', path, json=body, headers=headers)
        assert r.status_code == status, (path, r.status_code, status)
        return r

    def reset(self, n=1):
        body = {r+'_token': self.tokens[r] for r in ('feed','scanner','ops')}
        body.update(teams=[dict(team_id='t', token=self.tokens['team'])],
                    deployments=[dict(deployment_id=f'd{i:03}', team_id='t',
                                      criticality=3, windows=list(range(7))) for i in range(n)])
        self.call('/_test/reset', body=body, status=204)

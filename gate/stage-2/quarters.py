"""Use one policy container at a time. See README for environment."""
import argparse
import json
from pathlib import Path

import held
import world_2 as world

parser = argparse.ArgumentParser()
parser.add_argument('url')
parser.add_argument('policy', choices=['baseline', 'default'])
parser.add_argument('reference', type=Path)
parser.add_argument('--smoke', action='store_true')
args = parser.parse_args()
cases = ([(37, dict(days=7, teams=2, deployments=12, packages=12, advisories=16))]
         if args.smoke else [(713, {}), (2041, {}), (9077, world.largest())])
losses = {} if args.policy == 'baseline' else json.loads(args.reference.read_text())
for seed, profile in cases:
    identity = json.dumps([seed, profile], sort_keys=True)
    http = world.Http(args.url)
    try:
        played = world.World(world.make_quarter(seed, **profile), http, 2)
        result = played.play()
        world.audit(played)
        assert result.days == profile.get('days', 90)
        assert http.slowest < 1, http.slowest
        if args.policy == 'baseline':
            losses[identity] = result.loss
        start = losses[identity]
        print(json.dumps(dict(policy=args.policy, seed=seed, days=result.days,
                              loss=result.loss, baseline=start, calls=http.calls,
                              slowest=http.slowest, audit=True,
                              score=held.quarter_score(result.loss, start) if start else None)),
              flush=True)
    finally:
        http.close()
if args.policy == 'baseline':
    with args.reference.open('x') as output:
        json.dump(losses, output)

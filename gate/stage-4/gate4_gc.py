"""Observe client GC without changing collection thresholds or scheduling."""
import gc
import json
import time
events = []
began = {}

def callback(phase, info):
    now = time.monotonic()
    gen = info['generation']
    if phase == 'start':
        began[gen] = now
    elif gen in began:
        events.append((began.pop(gen), now, gen))

gc.callbacks.append(callback)

def measure(start, end, method, path, details=None, *, force=False):
    # Bound both ends. A pause can overlap several concurrent requests.
    spans = []
    for left, right, generation in reversed(events):
        if right <= start:
            break
        overlap = min(end, right) - max(start, left)
        if overlap > 0:
            spans.append((generation, overlap))
    raw = end - start
    adjusted = raw - sum(t for _, t in spans)
    threshold = 10 if path in ('/_test/reset','/_test/import') else .8
    if force or raw >= .05 or adjusted > threshold:
        print('latency', json.dumps(dict(method=method,path=path,details=details,
              raw=raw,gc_by_generation=spans,adjusted=adjusted,
              over=adjusted>threshold or (threshold<1 and raw>1))), flush=True)
    return raw, adjusted, spans

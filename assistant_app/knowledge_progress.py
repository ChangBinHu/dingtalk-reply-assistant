"""Ephemeral throughput estimates; counts remain authoritative in SQLite."""
import math
import threading
import time


class ProgressMeter:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.samples = {}

    def reset(self, key, done):
        with self.lock:
            self.samples[key] = dict(at=self.clock(), done=done, rate=None, samples=0)

    def record(self, key, done):
        now = self.clock()
        with self.lock:
            old = self.samples.get(key)
            if not old or done < old['done'] or now-old['at'] > 300:
                self.samples[key] = dict(at=now, done=done, rate=None, samples=0)
                return
            delta, seconds = done-old['done'], now-old['at']
            if delta <= 0 or seconds < 1:
                return
            rate = delta/seconds
            old.update(at=now,done=done,rate=rate if old['rate'] is None else .5*rate+.5*old['rate'],samples=old['samples']+1)

    def view(self, key, done, total=None, running=True, complete=False):
        with self.lock:
            sample = self.samples.get(key, {})
            rate = sample.get('rate') if running and self.clock()-sample.get('at',0)<=300 and sample.get('samples',0)>=2 else None
        remaining = max(0,total-done) if total is not None else None
        return dict(done=done,total=total,remaining=remaining,
                    percent=100 if complete else min(100,round(done/total*100,1)) if total else None,
                    rate_per_minute=round(rate*60,1) if rate else None,
                    eta_seconds=0 if complete else math.ceil(remaining/rate) if rate and remaining is not None and remaining>0 else None)

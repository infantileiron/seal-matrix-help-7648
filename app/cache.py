"""Process-local read caches for immutable, checksum-protected catalog state.

A published generation's documents never change: a new publication always
creates a new generation. Policies are likewise content-addressed by
revision. Re-materializing and re-parsing up to 2000 JSON records on every
query is the hot-path bottleneck under 24-way concurrency, so verified state
is cached per database file.

Entries are keyed by the database origin plus an immutable version key, so a
cache hit can never serve data belonging to another version. When a verifier
is supplied it runs on every call and re-proves the cached value against
durable storage; ttl=0 keeps that guarantee strict while the cache still
collapses concurrent loads and avoids re-parsing the JSON payload. Caches are
bounded by an LRU cap to keep resident memory predictable.
"""
import threading
import time
from collections import OrderedDict

MAX_ENTRIES = 64


class _TTLOrderedCache:
    def __init__(self, max_entries=MAX_ENTRIES):
        self._entries = OrderedDict()
        self._locks = {}
        self._guard = threading.Lock()
        self._max = max_entries

    def _lock_for(self, key):
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def get_or_load(self, key, loader, *, verifier=None, ttl=0.0):
        """Return a cached value or load it once for concurrent callers.

        With the default ttl=0 a verifier (if given) runs on every call.
        A positive ttl skips re-verification within the window. A cache
        without a verifier treats entries as immutable and only evicts via
        the LRU cap.
        """
        now = time.monotonic()
        with self._guard:
            entry = self._entries.get(key)
        if entry is not None and verifier is None:
            return entry[0]
        if entry is not None and ttl > 0 and now - entry[1] < ttl:
            return entry[0]
        lock = self._lock_for(key)
        with lock:
            with self._guard:
                entry = self._entries.get(key)
            now = time.monotonic()
            if entry is not None and verifier is None:
                return entry[0]
            if entry is not None and ttl > 0 and now - entry[1] < ttl:
                return entry[0]
            value = entry[0] if entry is not None else loader()
            if verifier is not None:
                verifier(value)
            with self._guard:
                self._entries[key] = (value, now)
                self._entries.move_to_end(key)
                while len(self._entries) > self._max:
                    old_key, _ = self._entries.popitem(last=False)
                    self._locks.pop(old_key, None)
            return value

    def invalidate(self, key):
        with self._guard:
            self._entries.pop(key, None)
            self._locks.pop(key, None)


SNAPSHOTS = _TTLOrderedCache()
POLICIES = _TTLOrderedCache()

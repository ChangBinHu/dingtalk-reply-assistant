"""Session-local account metadata for display. Adoption always checks afresh."""
import threading


class AccountCache:
    def __init__(self, reader):
        self.reader = reader
        self.lock = threading.Lock()
        self.entries = {}
        self.pending = {}

    def clear(self):
        with self.lock:
            self.entries.clear()
            self.pending.clear()

    def get(self, profile, fresh=False):
        with self.lock:
            if not fresh and profile in self.entries:
                return dict(self.entries[profile])
            # A late read must not overwrite a newer check or survive reconnect.
            ticket = object()
            self.pending[profile] = ticket
            self.entries.pop(profile, None)
        try:
            value = self.reader(profile)
            with self.lock:
                if self.pending.get(profile) is ticket:
                    self.entries[profile] = dict(value)
            return dict(value)
        except Exception:
            with self.lock:
                if self.pending.get(profile) is ticket:
                    self.entries.pop(profile, None)
            raise
        finally:
            with self.lock:
                if self.pending.get(profile) is ticket:
                    self.pending.pop(profile, None)

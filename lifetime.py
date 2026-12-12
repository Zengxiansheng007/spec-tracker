"""One live connection per document. Only the final disconnect starts the grace period."""
import threading
import time


class Lifetime:
    def __init__(self, grace=15 * 60, clock=time.monotonic):
        self.clock = clock
        self.grace = grace
        self.lock = threading.RLock()
        self.pages = 0
        self.deadline = clock() + grace

    def enter(self):
        with self.lock:
            self.pages += 1
            self.deadline = None

    def leave(self):
        with self.lock:
            self.pages -= 1
            if not self.pages:
                self.deadline = self.clock() + self.grace

    def expired(self):
        with self.lock:
            return self.deadline is not None and self.clock() >= self.deadline

"""One bounded queue of encoded batches; producer owns its HTTP session.

There are at most capacity queued batches, one consumer batch and one request
in flight. close wakes a producer blocked on a full queue, and never waits for
a network timeout on the UI thread.
"""
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter
from src.core.observability import worker_target, observe


class Prefetch:
    def __init__(self, factory, *, capacity=2, stop=None):
        if type(capacity) is not int or not 1 <= capacity <= 4:
            raise ValueError("prefetch capacity must be an integer from 1 to 4")
        self.queue = Queue(maxsize=capacity)
        self.cancel = Event()
        self.finished = Event()
        self.stop = stop
        self.factory = factory
        self.thread = Thread(target=worker_target(self._run), name="sensor-page-prefetch", daemon=True)

    def stopped(self):
        return self.cancel.is_set() or (self.stop is not None and self.stop.is_set())

    def _put(self, value):
        started = perf_counter()
        while not self.stopped():
            try:
                self.queue.put(value, timeout=.05)
                observe('prefetch.producer_wait', perf_counter()-started)
                observe('prefetch.depth', self.queue.qsize(), unit='batches')
                return True
            except Full:
                pass
        return False

    def _run(self):
        iterator = None
        try:
            iterator = self.factory(self.stopped)
            for value in iterator:
                if not self._put(("value", value)) or self.stopped():
                    return
            self._put(("done", None))
        except Exception as exc:
            self._put(("error", exc))
        finally:
            try:
                if iterator is not None and hasattr(iterator, "close"):
                    iterator.close()
            finally:
                self.finished.set()

    def __enter__(self):
        self.thread.start()
        return self

    def __iter__(self):
        return self.items()

    def items(self, on_wait=None, *, prebuffer=False):
        # Only prime once. A short recording or error must not wait forever
        # for a full queue; the producer's final event closes that case.
        while prebuffer and not self.stopped() and not self.queue.full() and not self.finished.is_set():
            if on_wait is not None and on_wait() is False:
                self.cancel.set()
                return
            self.finished.wait(.01)
        while not self.stopped():
            started = perf_counter()
            try:
                kind, value = self.queue.get(timeout=.05)
            except Empty:
                observe('prefetch.consumer_wait', perf_counter()-started)
                if on_wait is not None and on_wait() is False:
                    self.cancel.set()
                    return
                continue
            observe('prefetch.consumer_wait', perf_counter()-started)
            if kind == "error":
                raise value
            if kind == "done":
                return
            yield value

    def close(self):
        self.cancel.set()
        while True:
            try:
                self.queue.get_nowait()
            except Empty:
                break
        if self.thread.ident is not None:
            self.thread.join(timeout=.1)
        return self.thread.is_alive()

    def __exit__(self, *args):
        self.close()

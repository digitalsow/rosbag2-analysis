"""Run/step correlation and bounded phase measurements, without GUI imports.

Context variables identify work, while a shared, locked collector receives
measurements from copied worker contexts. No config, query strings or sensor
payloads enter the collector. Percentiles use the latest 512 observations.
"""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
import logging
import re
from threading import RLock
from time import perf_counter
from uuid import uuid4

_run = ContextVar('processing_run', default=None)
_step = ContextVar('processing_step', default='-')
logger = logging.getLogger(__name__)


@dataclass
class RunContext:
    run_id: str = field(default_factory=lambda: uuid4().hex)
    started_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    _values: dict = field(default_factory=dict, repr=False)
    _lock: object = field(default_factory=RLock, repr=False)

    def observe(self, name, value, *, unit='seconds', step=None, topic=None, endpoint=None):
        key = (step or _step.get(), name, unit, topic, endpoint)
        with self._lock:
            row = self._values.setdefault(key, dict(count=0, total=0.0, min=value, max=value, recent=deque(maxlen=512)))
            row['count'] += 1
            row['total'] += value
            row['min'], row['max'] = min(row['min'], value), max(row['max'], value)
            row['recent'].append(value)

    def summary(self):
        with self._lock:
            rows = []
            for (step, name, unit, topic, endpoint), value in self._values.items():
                samples = sorted(value['recent'])
                rows.append(dict(step=step, phase=name, unit=unit, topic=topic, endpoint=endpoint,
                    **{k: value[k] for k in ('count', 'total', 'min', 'max')},
                    p50=samples[int((len(samples)-1)*.5)], p95=samples[int((len(samples)-1)*.95)],
                    percentile_sample_count=len(samples)))
            return rows


def current_run():
    return _run.get()


def run_id():
    return current_run().run_id if current_run() is not None else uuid4().hex


@contextmanager
def run_scope(context=None):
    context = context or current_run() or RunContext()
    token = _run.set(context)
    try:
        yield context
    finally:
        _run.reset(token)


@contextmanager
def step_scope(identifier):
    token = _step.set(identifier)
    try:
        yield
    finally:
        _step.reset(token)


def observe(name, value, *, unit='seconds', topic=None):
    if current_run() is not None:
        current_run().observe(name, value, unit=unit, topic=topic)


@contextmanager
def measure(name, *, topic=None):
    started = perf_counter()
    try:
        yield
    finally:
        observe(name, perf_counter()-started, topic=topic)


def run_entry(function):
    """Entry points share an existing run (CLI → pipeline), never replace it."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        with run_scope() as run:
            started = perf_counter()
            try:
                result = function(*args, **kwargs)
            finally:
                run.observe('run.' + function.__name__, perf_counter()-started)
            if hasattr(result, 'run_id') and hasattr(result, 'metrics'):
                result.run_id = run.run_id
                result.started_at_utc = run.started_at_utc
                result.metrics = run.summary()
            return result
    return wrapped


def worker_target(function):
    context = copy_context()
    return lambda: context.run(function)


class CorrelationFilter(logging.Filter):
    def filter(self, record):
        if not hasattr(record, 'run_id'):
            record.run_id = current_run().run_id if current_run() else '-'
        if not hasattr(record, 'step_id'):
            record.step_id = _step.get()
        return True


def configure_logging():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)-7s | %(name)s | '
                        'run=%(run_id)s step=%(step_id)s | %(message)s')
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, CorrelationFilter) for f in handler.filters):
            handler.addFilter(CorrelationFilter())


def safe_request_id(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', value) else None


class ObservedResponse:
    """Response adapter: time socket reads separately from caller processing.

    Headers-ready includes connection/server preparation. First-body time is
    measured when consumption begins; it is unavailable for an empty body.
    A request summary is emitted once, on full consumption or close/error.
    """
    def __init__(self, raw, run, step, method, endpoint, request_id, started, headers_s):
        self.raw, self.run, self.step = raw, run, step
        self.method, self.endpoint, self.request_id = method, endpoint, request_id
        self.started, self.headers_s = started, headers_s
        self.server_id = safe_request_id(raw.headers.get('X-Request-ID'))
        self.download_s, self.received, self.first_s = 0.0, 0, None
        self.complete, self.emitted, self.cached = False, False, False
        self.closed = False

    def __getattr__(self, key):
        return getattr(self.raw, key)

    def _received(self, count):
        if count and self.first_s is None:
            self.first_s = perf_counter()-self.started
        self.received += count

    @property
    def content(self):
        if self.cached:
            return self.raw.content
        if self.raw._content is False:
            value = b''.join(self.iter_content(chunk_size=64*1024))
            self.raw._content, self.raw._content_consumed = value, True
        else:
            value = self.raw.content
            self.received += len(value)
        self.cached, self.complete = True, True
        self.finish()
        return value

    def json(self, **kwargs):
        self.content
        with run_scope(self.run), step_scope(self.step), measure('json.decode'):
            return self.raw.json(**kwargs)

    def iter_content(self, *args, **kwargs):
        if self.complete:
            yield from self.raw.iter_content(*args, **kwargs)
            return
        iterator = iter(self.raw.iter_content(*args, **kwargs))
        while True:
            started = perf_counter()
            try:
                chunk = next(iterator)
            except StopIteration:
                self.download_s += perf_counter()-started
                self.complete = True
                self.finish()
                return
            except BaseException:
                self.download_s += perf_counter()-started
                self.finish('read_error')
                raise
            self.download_s += perf_counter()-started
            self._received(len(chunk))
            yield chunk

    def finish(self, outcome=None):
        if self.emitted:
            return
        self.emitted = True
        for name, value, unit in (('http.headers', self.headers_s, 'seconds'),
                                  ('http.download', self.download_s, 'seconds'),
                                  ('http.bytes', self.received, 'bytes')):
            self.run.observe(name, value, unit=unit, step=self.step, endpoint=self.endpoint)
        if self.first_s is not None:
            self.run.observe('http.first_body_observed', self.first_s, step=self.step, endpoint=self.endpoint)
        status = self.raw.status_code
        outcome = outcome or ('ok' if 200 <= status < 300 else 'http_error')
        if outcome == 'read_error' or status >= 500:
            level = logging.ERROR
        elif status >= 400 or not self.complete:
            level = logging.WARNING
        else:
            level = logging.INFO
        logger.log(
            level,
            'HTTP %s %s client_request_id=%s api_request_id=%s status=%s '
            'headers_s=%.6f download_s=%.6f bytes=%d complete=%s outcome=%s',
            self.method, self.endpoint, self.request_id, self.server_id or '-', status,
            self.headers_s, self.download_s, self.received, self.complete, outcome,
            extra={'run_id': self.run.run_id, 'step_id': self.step},
        )

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.raw.close()
        finally:
            self.finish('closed_early' if not self.complete else None)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def observed_request(session, run, method, url, *, _dispatch=None, **kwargs):
    """No payload/query logging; only bounded correlation headers are retained."""
    from urllib.parse import urlsplit
    identifier, started = uuid4().hex, perf_counter()
    headers = dict(kwargs.pop('headers', None) or {})
    headers['X-Client-Request-ID'], headers['X-Run-ID'] = identifier, run.run_id
    endpoint, step = urlsplit(url).path, _step.get()
    try:
        raw = (_dispatch(url, headers=headers, **kwargs) if _dispatch is not None
               else session.request(method, url, headers=headers, **kwargs))
    except BaseException as error:
        # Keep correlation even when no response headers arrived. The transport
        # translates Requests exceptions but preserves them as __cause__.
        error.client_request_id = identifier
        run.observe('http.headers_failed', perf_counter()-started, step=step, endpoint=endpoint)
        logger.error(
            'HTTP %s %s client_request_id=%s outcome=connection_failed error_type=%s',
            method, endpoint, identifier, type(error).__name__,
            extra={'run_id': run.run_id, 'step_id': step},
        )
        raise
    return ObservedResponse(raw, run, step, method, endpoint, identifier, started, perf_counter()-started)

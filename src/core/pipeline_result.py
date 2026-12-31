"""Serializable execution outcomes; data stays in memory, secrets stay out of JSON."""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from types import SimpleNamespace
from typing import Any

from src.core.observability import RunContext, current_run, run_id, run_scope, safe_request_id, step_scope

logger = logging.getLogger(__name__)
_step_listener = ContextVar("pipeline_step_listener", default=None)


@contextmanager
def step_listener(callback):
    """Observe this execution only; never attach global handlers across jobs."""
    token = _step_listener.set(callback)
    try:
        yield
    finally:
        _step_listener.reset(token)


def _notify(value):
    callback = _step_listener.get()
    if callback is not None:
        callback(value)


class OperationError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class OperationCancelled(Exception):
    """Explicit user cancellation, distinct from failed validation or execution."""


@dataclass
class StepValue:
    value: Any = None
    quality: dict = field(default_factory=dict)
    artifacts: dict = field(default_factory=dict)
    partial: bool = False


@dataclass
class StepResult:
    id: str
    status: str
    required: bool = True
    code: str | None = None
    message: str = ""
    quality: dict = field(default_factory=dict)
    artifacts: dict = field(default_factory=dict)
    value: Any = field(default=None, repr=False)
    duration_s: float | None = None
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self):
        return {key: getattr(self, key) for key in
                ("id", "status", "required", "code", "message", "quality", "artifacts", "duration_s", "diagnostics")}


@dataclass
class PipelineResult:
    steps: list[StepResult] = field(default_factory=list)
    scalars: dict = field(default_factory=dict)
    extracted_data: Any = field(default_factory=SimpleNamespace, repr=False)
    vectors: Any = field(default_factory=SimpleNamespace, repr=False)
    cancelled: bool = False
    run_id: str = field(default_factory=run_id)
    started_at_utc: str | None = None
    metrics: list = field(default_factory=list)
    _observer: Any = field(default=None, repr=False)

    @property
    def status(self):
        if self.cancelled:
            return "cancelled"
        if any(s.code == "invalid_config" for s in self.steps):
            return "invalid_configuration"
        if any(s.required and s.status in ("failed", "skipped") for s in self.steps):
            return "failed"
        if any(s.status in ("failed", "skipped", "partial") for s in self.steps):
            return "partial"
        return "succeeded"

    @property
    def exit_code(self):
        return {"succeeded": 0, "failed": 1, "invalid_configuration": 2,
                "partial": 3, "cancelled": 130}[self.status]

    def get(self, identifier):
        return next((step for step in reversed(self.steps) if step.id == identifier), None)

    def to_dict(self):
        # Config, namespaces and sensor payloads are intentionally excluded.
        from src.core.version import __version__
        return {"client_version": __version__, "schema": "post_processing_result_v1", "status": self.status,
                "exit_code": self.exit_code, "steps": [s.to_dict() for s in self.steps],
                "scalars": self.scalars, "run_id": self.run_id,
                "started_at_utc": self.started_at_utc, "metrics": self.metrics}


def _log_step(identifier, step, duration):
    """Report stable diagnostics without exception text, configuration or payloads."""
    status = step.status if step else "interrupted"
    level = {
        "failed": logging.ERROR,
        "interrupted": logging.ERROR,
        "skipped": logging.WARNING,
        "partial": logging.WARNING,
    }.get(status, logging.INFO)
    details = []
    if step and step.code:
        details.append(f"code={safe_request_id(step.code) or 'unknown'}")
    if step:
        for name in ("status_code", "client_request_id", "api_request_id", "api_error_code"):
            value = step.diagnostics.get(name)
            if value is not None and safe_request_id(str(value)):
                details.append(f"{name}={value}")
    logger.log(level, "Step finished: %s status=%s duration_s=%.6f%s",
               identifier, status, duration, " " + " ".join(details) if details else "")


def execute_step(result, identifier, action, *, required=True, dependencies=()):
    """Run a single operation in the current job and notify progress listeners."""
    result._observer = current_run() or result._observer or RunContext(run_id=result.run_id)
    with run_scope(result._observer) as run, step_scope(identifier):
        result.run_id = run.run_id
        started = perf_counter()
        logger.info('Step started: %s', identifier)
        _notify({'step': identifier, 'status': 'running'})
        try:
            return _execute_step(result, identifier, action, required=required, dependencies=dependencies)
        finally:
            duration = perf_counter()-started
            step = result.get(identifier)
            if step is not None:
                step.duration_s = duration if step.status != 'skipped' else 0.0
            _notify({'step': identifier, 'status': step.status if step else 'interrupted', 'duration_s': duration})
            run.observe('step.total', duration)
            result.started_at_utc, result.metrics = run.started_at_utc, run.summary()
            _log_step(identifier, step, duration)


def _execute_step(result, identifier, action, *, required=True, dependencies=()):
    """Keep independent work runnable; never call work whose prerequisites failed.

    A partial prerequisite may still provide usable data. The consumer must
    validate its specific inputs (e.g. acceleration needs more than one speed).
    """
    unavailable = [name for name in dependencies if result.get(name) is None
                   or result.get(name).status not in ("succeeded", "partial")]
    if unavailable:
        step = StepResult(identifier, "skipped", required, "dependency_failed",
                          "Unavailable prerequisites: " + ", ".join(unavailable))
    else:
        try:
            payload = action()
            if not isinstance(payload, StepValue):
                payload = StepValue(payload)
            step = StepResult(identifier, "partial" if payload.partial else "succeeded", required,
                              "incomplete_data" if payload.partial else None,
                              "Requested output is incomplete; see quality details" if payload.partial else "",
                              payload.quality, payload.artifacts, payload.value)
        except (KeyboardInterrupt, OperationCancelled) as error:
            result.cancelled = True
            result.steps.append(StepResult(identifier, "cancelled", required,
                                          "interrupted" if isinstance(error, KeyboardInterrupt) else "cancelled_by_user",
                                          "Interrupted by user" if isinstance(error, KeyboardInterrupt) else str(error)))
            raise
        except Exception as error:
            step = StepResult(identifier, "failed", required,
                              getattr(error, "code", "execution_error"), str(error))
            step.diagnostics = {key: getattr(error, key) for key in (
                'run_id', 'client_request_id', 'api_request_id', 'api_error_code', 'status_code', 'method', 'endpoint')
                if getattr(error, key, None) is not None}
    result.steps.append(step)
    return step


def contains_data(value):
    """Check the supported in-memory data containers without importing pandas."""
    if value is None:
        return False
    if isinstance(value, (str, bytes)):
        return False
    if isinstance(value, SimpleNamespace):
        return any(contains_data(child) for child in vars(value).values())
    if isinstance(value, dict):
        return any(contains_data(child) for child in value.values())
    if hasattr(value, "empty"):
        return not value.empty
    try:
        return len(value) > 0
    except TypeError:
        return False


def require_data(value, name):
    if not contains_data(value):
        raise OperationError("no_data", f"No usable data for {name}")
    return value

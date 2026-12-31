"""Bounded prefetch resources and source-rate validation."""
from threading import Event
import pytest
from src.core.prefetch import Prefetch
from src.core.pipeline_result import OperationError
from src.core.sensor_controls import source_rate, lidar_transport_options

def test_priming_waits_for_configured_batches_and_short_sources_terminate():
    first, release, second = Event(), Event(), Event()
    def source(stopped):
        yield 'first'
        first.set()
        assert release.wait(2)
        second.set()
        yield 'second'
    calls = []
    def pump():
        calls.append('wait')
        release.set()
        return True
    with Prefetch(source, capacity=2) as reader:
        assert first.wait(2)
        assert list(reader.items(pump, prebuffer=True)) == ['first','second']
        assert second.is_set() and calls
    for values in [[], [1]]:
        with Prefetch(lambda stopped: iter(values), capacity=4) as reader:
            assert list(reader.items(prebuffer=True)) == values

def test_priming_errors_propagate_and_local_stop_remains_possible():
    def fail(stopped):
        raise OperationError('broken', 'source failed')
    with Prefetch(fail, capacity=4) as reader:
        with pytest.raises(OperationError, match='source failed'):
            list(reader.items(prebuffer=True))

def test_priming_is_cancellable_with_an_in_flight_request():
    started, release, closed = Event(), Event(), Event()
    def source(stopped):
        try:
            started.set()
            assert release.wait(2)
            if not stopped():
                yield 1
        finally:
            closed.set()
    try:
        with Prefetch(source, capacity=2) as reader:
            assert started.wait(2)
            assert list(reader.items(lambda: False, prebuffer=True)) == []
            assert reader.stopped()
    finally:
        release.set()
    assert closed.wait(2)

@pytest.mark.parametrize('value', [{}, {'count':0,'unit':'s'}, {'count':True,'unit':'s'}, {'count':1,'unit':'day'}, {'count':1.5,'unit':'min'}])
def test_invalid_source_rate_is_rejected(value):
    with pytest.raises(OperationError):
        source_rate(value)

def test_source_rate_supports_sub_fps_and_empty_means_all():
    assert source_rate(None) is None
    assert source_rate({'count':2,'unit':'min'}) == {'count':2,'unit':'min'}

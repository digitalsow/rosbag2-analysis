"""Correlation crosses workers; socket-read time excludes consumer work."""
import json
import logging
import tempfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import requests

from src.core.observability import (RunContext, ObservedResponse, current_run, run_scope,
                                    step_scope, measure, CorrelationFilter)
from src.core.pipeline_result import OperationError, PipelineResult, StepValue, execute_step
from src.core.prefetch import Prefetch
from src.core.rosbag_backend_client import RosbagBackendClient


class ObservabilityTests(unittest.TestCase):
    def test_steps_have_stable_run_id_durations_and_bounded_measurements(self):
        result = PipelineResult()
        for identifier in ('one', 'two'):
            execute_step(result, identifier, lambda: None)
        for step in result.steps:
            self.assertGreaterEqual(step.duration_s, 0)
        self.assertEqual({m['step'] for m in result.metrics}, {'one', 'two'})
        json.dumps(result.to_dict(), allow_nan=False)
        run = RunContext()
        for i in range(2000):
            run.observe('phase', i)
        self.assertEqual(run.summary()[0]['count'], 2000)
        self.assertEqual(run.summary()[0]['percentile_sample_count'], 512)

    def test_step_summary_uses_levels_and_safe_diagnostics(self):
        def fail():
            error = OperationError("missing_data", "private-message")
            error.api_request_id = "api-123"
            error.client_request_id = "unsafe/data"
            error.status_code = 404
            raise error

        result = PipelineResult()
        with self.assertLogs("src.core.pipeline_result", level="WARNING") as logs:
            execute_step(result, "fetch", fail)
            execute_step(result, "viewer", lambda: None, dependencies=("fetch",))
            execute_step(result, "export", lambda: StepValue(partial=True))
        self.assertEqual([item.levelno for item in logs.records], [logging.ERROR, logging.WARNING, logging.WARNING])
        for value in ("code=missing_data", "api_request_id=api-123", "status_code=404"):
            self.assertIn(value, logs.output[0])
        self.assertIn("code=dependency_failed", logs.output[1])
        self.assertIn("code=incomplete_data", logs.output[2])
        self.assertNotIn("private-message", str(logs.output))
        self.assertNotIn("unsafe/data", str(logs.output))

    def test_worker_inherits_run_and_step_context(self):
        run = RunContext()
        def produce(stopped):
            with measure('worker.work'):
                yield current_run().run_id
        with run_scope(run), step_scope('plots.lidar'):
            with Prefetch(produce) as worker:
                self.assertEqual(list(worker), [run.run_id])
        self.assertTrue(any(m['step'] == 'plots.lidar' and m['phase'] == 'worker.work' for m in run.summary()))
        self.assertIsNone(current_run())

    def test_parallel_run_contexts_keep_results_and_measurements_separate(self):
        def process(index):
            result, run = PipelineResult(), RunContext()
            with run_scope(run):
                execute_step(result, str(index), lambda: current_run().observe('own', index))
            self.assertEqual(result.run_id, run.run_id)
            self.assertEqual({m['step'] for m in result.metrics}, {str(index)})
            return result.run_id
        with ThreadPoolExecutor(max_workers=3) as pool:
            identifiers = list(pool.map(process, range(6)))
        self.assertEqual(len(set(identifiers)), 6)

    def test_topic_failure_keeps_server_code_separate_from_transport_status(self):
        cases = [
            ("/download_topic_data", 500, "export_failed", "export_failed"),
            ("/topic_index", 500, "internal_error", "internal_error"),
            ("/topic_index", 500, "unexpected", None),
            ("/other", 500, "export_failed", None),
            ("/topic_index", 429, "export_failed", None),
        ]
        with tempfile.TemporaryDirectory() as directory:
            cfg = dict(backend=dict(base_url="http://offline.invalid/service"), paths=dict(cache_dir=directory))
            with RosbagBackendClient(cfg) as client:
                for path, status, code, expected in cases:
                    with self.subTest(path=path, status=status, code=code):
                        reply = requests.Response()
                        reply.status_code = status
                        reply._content = ('{"error":"failed","code":"' + code + '"}').encode()
                        reply._content_consumed = True
                        reply.headers["X-Request-ID"] = "diag-test"
                        client.session.request = Mock(return_value=reply)
                        def request():
                            with client._get(path):
                                self.fail("HTTP failure returned data")
                        step = execute_step(PipelineResult(), "aquisition.fetch_gps_data", request)
                        self.assertEqual(step.code, "busy" if status == 429 else "http_error")
                        self.assertEqual(step.to_dict()["diagnostics"].get("api_error_code"), expected)
                        self.assertEqual(step.diagnostics["api_request_id"], "diag-test")
                        client.session.request.assert_called_once()

    def test_http_failure_ids_survive_in_results_without_logging_request_payloads(self):
        with tempfile.TemporaryDirectory() as directory, run_scope() as run:
            with RosbagBackendClient(dict(backend=dict(base_url='http://offline.invalid'),
                                         paths=dict(cache_dir=directory))) as client:
                reply = requests.Response()
                reply.status_code, reply._content = 429, b'{"error":"busy"}'
                reply._content_consumed = True
                reply.headers['X-Request-ID'] = 'api-123'
                client.session.request = Mock(return_value=reply)
                result = PipelineResult()
                def request():
                    with client._get('/selection', params={'private': 'do-not-log'}, json={'token': 'secret-payload'}):
                        pass
                with self.assertLogs('src.core.observability', level='INFO') as captured:
                    failed = execute_step(result, 'request', request)
                self.assertEqual(captured.records[-1].levelno, logging.WARNING)
                headers = client.session.request.call_args.kwargs['headers']
                self.assertEqual(headers['X-Run-ID'], run.run_id)
                self.assertEqual(failed.diagnostics['client_request_id'], headers['X-Client-Request-ID'])
                self.assertEqual(failed.diagnostics['api_request_id'], 'api-123')
                self.assertEqual(failed.code, 'busy')
                self.assertNotIn('do-not-log', str(captured.output))
                self.assertNotIn('secret-payload', str(captured.output))
                client.session.request.side_effect = requests.ConnectTimeout('private transport details')
                failed = execute_step(result, 'connect', request)
                self.assertEqual(failed.code, 'timeout')
                self.assertEqual(failed.diagnostics['run_id'], run.run_id)
                self.assertEqual(failed.diagnostics['client_request_id'],
                                 client.session.request.call_args.kwargs['headers']['X-Client-Request-ID'])

    def test_body_metrics_exclude_consumer_delay_and_emit_only_once(self):
        run, clock = RunContext(), [0.25]
        def chunks(**kwargs):
            clock[0] += .5
            yield b'ab'
            clock[0] += .25
            yield b'c'
        raw = SimpleNamespace(headers={'X-Request-ID': 'api-123'}, status_code=200,
                              iter_content=chunks, close=Mock())
        observed = ObservedResponse(raw, run, 'fetch', 'GET', '/test', 'client-123', 0, .25)
        with patch('src.core.observability.perf_counter', side_effect=lambda: clock[0]):
            iterator = observed.iter_content()
            self.assertEqual(next(iterator), b'ab')
            clock[0] += 20  # work by the consumer, not a socket read
            self.assertEqual(next(iterator), b'c')
            self.assertEqual(list(iterator), [])
            observed.close()
            observed.close()
        phases = {m['phase']: m for m in run.summary()}
        self.assertAlmostEqual(phases['http.download']['total'], .75)
        self.assertEqual(phases['http.bytes']['total'], 3)
        self.assertEqual(phases['http.first_body_observed']['total'], .75)
        self.assertEqual(phases['http.download']['count'], 1)
        self.assertEqual(phases['http.download']['endpoint'], '/test')
        raw.close.assert_called_once()

    def test_log_filter_adds_run_and_step_without_payloads(self):
        run = RunContext()
        with run_scope(run), step_scope('fetch'):
            record = logging.LogRecord('test', logging.INFO, '', 0, 'safe', (), None)
            CorrelationFilter().filter(record)
        self.assertEqual(record.run_id, run.run_id)
        self.assertEqual(record.step_id, 'fetch')

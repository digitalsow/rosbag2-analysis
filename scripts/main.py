"""Standalone post-processing CLI; execution outcomes are shared with future adapters."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.configuration import ConfigError, read_yaml
from src.core.pipeline import run_pipeline
from src.core.pipeline_result import PipelineResult, StepResult
from src.core.observability import configure_logging, run_entry, current_run, measure

logger = logging.getLogger(__name__)


def parse_args():
    parser = argparse.ArgumentParser(description="Post-processing client for ROS bag backend")
    from src.core.version import __version__
    parser.add_argument("--version", action="version", version="post_processing_raw_data " + __version__)
    parser.add_argument("--ui", action="store_true", help="Open config helper UI before running")
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config/config.yaml"), help="Config YAML")
    parser.add_argument("--json", action="store_true", help="Print the structured execution summary")
    parser.add_argument('--profile', help='Recording profile ID, or auto (requires an unambiguous match)')
    parser.add_argument("--no-wait", action="store_true", help="Do not wait for input after desktop plots")
    return parser.parse_args()


def load_config(config_path):
    return read_yaml(config_path)


def find_namespace_paths(obj, pfad="", path_dict=None):
    """Return DataFrame paths and columns for a nested extracted-data namespace."""
    from types import SimpleNamespace
    import pandas as pd

    if path_dict is None:
        path_dict = {}
    if isinstance(obj, pd.DataFrame):
        path_dict[pfad] = list(obj.columns)
        return [pfad], path_dict
    paths = []
    if isinstance(obj, SimpleNamespace):
        for name, value in vars(obj).items():
            child_path = f"{pfad}.{name}" if pfad else name
            paths.extend(find_namespace_paths(value, child_path, path_dict)[0])
    return paths, path_dict


def init_backend_client(cfg):
    from src.core.rosbag_backend_client import RosbagBackendClient
    client = RosbagBackendClient(cfg)
    logger.info("Client configured for %s; connectivity is checked during metadata retrieval.", client.BASE_URL)
    return client


@run_entry
def main():
    configure_logging()
    args = parse_args()
    result = PipelineResult()
    try:
        with measure('configuration.load'):
            cfg = load_config(Path(args.config))
            if args.profile:
                cfg['recording_profile'] = args.profile
        result = run_pipeline(cfg, args=args, client_factory=init_backend_client)
        if (not args.json and not args.no_wait and sys.stdin.isatty()
                and any(s.id.startswith("plots.") and s.status == "succeeded" for s in result.steps)):
            input("Enter drücken zum Beenden")
    except KeyboardInterrupt:
        result.cancelled = True
    except ConfigError as error:
        result.steps.append(StepResult("configuration.load", "failed", True, error.code, str(error)))
    except Exception as error:
        result.steps.append(StepResult("pipeline.unexpected", "failed", True,
                                       getattr(error, "code", "execution_error"), str(error)))
    run = current_run()
    if run is not None:
        result.metrics, result.started_at_utc = run.summary(), run.started_at_utc
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, allow_nan=False))
    else:
        for step in result.steps:
            if step.status != "succeeded":
                logger.warning("%s: %s (%s) %s", step.id, step.status, step.code, step.message)
        logger.info("Processing status: %s; exit code: %d", result.status, result.exit_code)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Private job process; invoked by Studio, also usable by other headless hosts."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.web_analysis import atomic_json, run_web_analysis


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('request', type=Path)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding='utf-8'))
    # Linux worker limits apply to this process and its threads only.
    if os.name == 'posix':
        import resource
        for name, value in [('RLIMIT_AS', request['limits'].get('memory_bytes', 8589934592)),
                            ('RLIMIT_FSIZE', request['limits']['max_bytes'])]:
            resource.setrlimit(getattr(resource, name), (value, value))
    def interrupted(*_):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, interrupted)
    def event(value):
        atomic_json(args.request.parent / 'progress.json', value)
    limits = {k: request['limits'][k] for k in ('max_frames', 'max_points', 'max_bytes')}
    result = run_web_analysis(request['config'], args.request.parent / 'output', limits=limits, event=event,
                              work_dir=args.request.parent)
    return result.exit_code

if __name__ == '__main__':
    sys.exit(main())

import json
from pathlib import Path
import subprocess
import sys
from src.core.version import __version__
from src.core.pipeline_result import PipelineResult


def test_cli_version_needs_no_recording_or_api():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, '-B', 'scripts/main.py', '--version'], cwd=root,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == 'post_processing_raw_data ' + __version__
    assert PipelineResult().to_dict()['client_version'] == __version__


def test_version_helper_increases_without_inventing_compatibility(tmp_path):
    root = Path(__file__).resolve().parents[1]
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    (scripts / 'bump_version.py').write_bytes((root / 'scripts/bump_version.py').read_bytes())
    (tmp_path / 'VERSION').write_text('0.1.9\n')
    (tmp_path / 'compatibility.json').write_text('{"pairs": []}')
    for part, expected in [('patch', '0.1.10'), ('minor', '0.2.0'), ('major', '1.0.0')]:
        subprocess.run([sys.executable, '-B', str(scripts/'bump_version.py'), '--part', part], check=True)
        assert (tmp_path / 'VERSION').read_text().strip() == expected
    assert json.loads((tmp_path / 'compatibility.json').read_text()) == {'pairs': []}

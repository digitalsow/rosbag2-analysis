#!/usr/bin/env python3
"""Capture the current interpreter and optional native runtimes; never install or run Docker.

This standalone stdlib-only helper is distributed identically in both research
repositories. Collection is not validation. Run it in the actual experiment
process environment, alongside its test/result evidence.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
from importlib import metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys

SCHEMA = 'research-environment.v1'
FEATURES = {
    'analysis': ('numpy', 'pandas', 'pyarrow', 'scipy', 'PyYAML', 'requests',
                 'matplotlib', 'plotly', 'pyproj', 'openpyxl',
                 ('opencv-python', 'opencv-python-headless', 'opencv-contrib-python', 'opencv-contrib-python-headless')),
    'desktop': ('open3d', ('opencv-python', 'opencv-contrib-python')),
    'yolo': ('torch', 'torchvision', ('ultralytics', 'ultralytics-opencv-headless')),
    'api': ('Flask', 'numpy', 'pandas', 'pyarrow', 'scipy', 'PyYAML', 'pyproj',
            'pytz', 'rosbags', 'mcap', 'laspy', 'lazrs'),
    'docs': ('mkdocs',),
    'tests': ('pytest',),
    'mcap-compression': ('lz4', 'zstandard'),
    'laz': ('laspy', 'lazrs'),
    'schema-validation': ('jsonschema', 'openapi-spec-validator'),
}
ROS_PACKAGES = ('rosbag2_py', 'rosbag2_storage', 'rosbag2_storage_sqlite3',
                'rosbag2_storage_mcap', 'rclpy', 'rosidl_runtime_py',
                'sensor_msgs', 'std_msgs', 'imp_bridge', 'anemometer_msg')
DECODERS = ('api/core/camera_codec.py', 'api/core/camera_storage.py',
            'api/core/pointcloud_codec.py', 'api/core/storage_access.py', 'api/core/storage_window.py',
            'src/core/camera_frames.py', 'src/core/camera_detection.py',
            'src/core/lidar_context.py', 'src/core/rosbag_backend_client.py',
            'src/core/lidar_camera_projection.py', 'src/core/lidar_camera_overlay.py')


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def canonical(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def run(command, cwd=None, timeout=30):
    """Never return stderr/absolute paths or implicitly invoke a shell."""
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=timeout,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1', 'GIT_OPTIONAL_LOCKS':'0'})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'status':'unavailable', 'reason':type(exc).__name__}
    if result.returncode:
        return {'status':'failed', 'exit_code':result.returncode,
                'stderr_sha256':sha256(result.stderr).hexdigest()}
    return {'status':'collected', 'text':result.stdout.decode('utf-8', errors='strict').strip()}


def inventory():
    packages = {}
    for distribution in metadata.distributions():
        name, version = distribution.metadata.get('Name'), distribution.version
        if not name or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
            continue
        if not re.fullmatch(r'[A-Za-z0-9_.+!\-]+', version or ''):
            raise ValueError('Unsafe or missing package version: ' + name)
        item = packages.setdefault(canonical(name), {'name':name, 'versions':set(), 'direct_source':False})
        item['versions'].add(version)
        # Direct URL metadata can contain credentials/private paths: retain only its presence.
        item['direct_source'] |= distribution.read_text('direct_url.json') is not None
    return [{**item, 'versions':sorted(item['versions'])} for _, item in sorted(packages.items())]


def features(names, packages):
    installed = {canonical(item['name']):item for item in packages}
    result = {}
    for name in sorted(FEATURES):
        dependencies, missing, ambiguous = [], [], []
        for requirement in FEATURES[name]:
            alternatives = (requirement,) if isinstance(requirement, str) else requirement
            present = [installed[canonical(candidate)] for candidate in alternatives if canonical(candidate) in installed]
            dependencies.append({'one_of':list(alternatives), 'installed':[item['name'] for item in present]})
            if not present:
                missing.append(list(alternatives))
            ambiguous += [item['name'] for item in present if len(item['versions']) != 1]
        result[name] = {'selected':name in names, 'dependencies':dependencies, 'missing':missing,
                        'ambiguous_versions':ambiguous, 'runtime_validation':'not_run'}
    opencv = [item['name'] for item in packages if canonical(item['name']).startswith(('opencv-python', 'opencv-contrib-python'))]
    return result, opencv if len(opencv)>1 else []


def repository(root):
    prefix = ['git', '-c', 'safe.directory='+root.as_posix(), '-C', str(root)]
    commit = run(prefix+['rev-parse', 'HEAD'])
    status = run(prefix+['status', '--porcelain', '--untracked-files=normal'])
    return {'commit':commit.get('text'),
            'dirty':bool(status['text']) if status['status']=='collected' else None,
            'git_status':status['status'],
            'version':(root/'VERSION').read_text(encoding='utf-8').strip() if (root/'VERSION').is_file() else None}


def sources(root):
    paths = sorted(set([*root.glob('requirements*.txt'), *root.glob('*Dockerfile*'),
                        root/'VERSION', root/'tools/capture_environment.py',
                        *[root/name for name in DECODERS]]))
    hashes = {path.relative_to(root).as_posix():digest(path) for path in paths if path.is_file()}
    interfaces = root/'interfaces/provenance.json'
    provenance = None
    if interfaces.is_file():
        provenance = json.loads(interfaces.read_text(encoding='utf-8'))
        hashes['interfaces/provenance.json'] = digest(interfaces)
        for package in provenance['packages']:
            for item in package['files']:
                file = (root/'interfaces'/package['name']/item['path']).resolve()
                if not file.is_relative_to((root/'interfaces').resolve()) or not file.is_file():
                    raise ValueError('Invalid decoder provenance file')
                actual = digest(file)
                if actual != item['sha256']:
                    raise ValueError('Decoder provenance hash mismatch: '+package['name']+'/'+item['path'])
                hashes[file.relative_to(root).as_posix()] = actual
    bases = []
    for path in root.glob('*Dockerfile*'):
        for line in path.read_text(encoding='utf-8').splitlines():
            match = re.match(r'^FROM\s+(\S+)', line, re.I)
            if match:
                bases.append({'dockerfile':path.name, 'declared_reference':match[1],
                              'used_build_digest':'not_observed'})
    return {'sha256':hashes, 'decoder_interfaces':provenance, 'declared_image_bases':bases}


def images(file):
    if file is None:
        return {'status':'not_supplied', 'items':[]}
    raw = json.loads(file.read_text(encoding='utf-8-sig'))
    if not isinstance(raw,list) or not raw:
        raise ValueError('Image metadata must be a nonempty JSON list')
    result, roles = [], set()
    for item in raw:
        role = item.get('role','')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', role) or role in roles:
            raise ValueError('Image role must be unique and portable')
        roles.add(role)
        image_id = item.get('image_id','')
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
            raise ValueError('Missing immutable image ID')
        if item.get('container_image_id') != image_id:
            raise ValueError('Container and inspected image IDs do not match')
        digests = item.get('repo_digests') or []
        if not isinstance(digests,list) or any(not re.fullmatch(r'[A-Za-z0-9._:/-]+@sha256:[0-9a-f]{64}', entry) for entry in digests):
            raise ValueError('Image digests must use repository@sha256:...')
        if any(not isinstance(item.get(key),str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',item[key]) for key in ('os','architecture')):
            raise ValueError('Image OS and architecture must be portable identifiers')
        result.append({'role':role,'image_id':image_id,'container_image_id':image_id,
                       'repo_digests':sorted(digests), 'registry_pullable_digest':bool(digests),
                       'os':item.get('os'), 'architecture':item.get('architecture')})
    return {'status':'supplied_metadata', 'source_sha256':digest(file), 'items':result}


def probe(code, timeout=45):
    result = run([sys.executable,'-B','-c',code],timeout=timeout)
    if result['status']!='collected':
        return result
    try:
        return {'status':'collected', 'observations':json.loads(result['text'])}
    except (ValueError,TypeError):
        return {'status':'failed','reason':'non_json_probe_output'}


def ros_probe():
    code = '''
import json, hashlib, xml.etree.ElementTree as ET
from pathlib import Path
from ament_index_python.packages import get_package_share_directory
import rosbag2_py
packages = {}
for name in NAMES:
    try:
        source = Path(get_package_share_directory(name)) / 'package.xml'
        raw = source.read_bytes()
        packages[name] = {'version':ET.fromstring(raw).findtext('version'), 'package_xml_sha256':hashlib.sha256(raw).hexdigest()}
    except Exception as exc:
        packages[name] = {'status':'unavailable','reason':type(exc).__name__}
print(json.dumps({'packages':packages,'registered_readers':sorted(rosbag2_py.get_registered_readers())}))
'''.replace('NAMES',repr(ROS_PACKAGES))
    result = probe(code)
    result['distribution'] = os.environ.get('ROS_DISTRO')
    result['native_bag_validation'] = 'not_run'
    if platform.system()=='Linux':
        installed = run(['dpkg-query','-W','-f=${binary:Package}\t${Version}\n','ros-jazzy-*'])
        if installed['status']=='collected':
            result['debian_packages'] = dict(line.split('\t',1) for line in installed['text'].splitlines() if '\t' in line)
        else:
            result['debian_packages_status'] = installed['status']
    return result


def gpu_probe():
    result = {'nvidia_smi':{'status':'unavailable'}}
    if shutil.which('nvidia-smi'):
        observation = run(['nvidia-smi','--query-gpu=name,driver_version,memory.total','--format=csv,noheader,nounits'])
        if observation['status']=='collected':
            result['nvidia_smi'] = {'status':'collected','devices':[
                {'name':row[0].strip(),'driver':row[1].strip(),'memory_mib':row[2].strip()}
                for row in csv.reader(io.StringIO(observation['text'])) if len(row)==3]}
        else:
            result['nvidia_smi'] = observation
    result['torch'] = probe('''
import json, torch
available = torch.cuda.is_available()
print(json.dumps({'version':torch.__version__,'cuda_runtime':torch.version.cuda,
 'hip_runtime':getattr(torch.version,'hip',None),'cudnn':torch.backends.cudnn.version(),
 'cuda_available':available,'deterministic_algorithms':torch.are_deterministic_algorithms_enabled(),
 'devices':[{'index':i,'name':torch.cuda.get_device_name(i),'capability':list(torch.cuda.get_device_capability(i)),
             'memory_bytes':torch.cuda.get_device_properties(i).total_memory} for i in range(torch.cuda.device_count())] if available else []}))
''')
    result['model_validation'] = 'not_run'
    return result


def python_probe():
    return probe('''
import importlib, json, hashlib
from pathlib import Path
result={}
for name in ('numpy','pandas','pyarrow','pyarrow.lib','scipy','cv2','yaml','matplotlib','plotly','pyproj','requests','openpyxl','mcap','rosbags'):
    try:
        module=importlib.import_module(name)
        file=getattr(module,'__file__',None)
        item={'status':'imported','version':getattr(module,'__version__',None)}
        if file:
            item['module_sha256']=hashlib.sha256(Path(file).read_bytes()).hexdigest()
        if name=='cv2' and file:
            item['native_binary_sha256']={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                for pattern in ('cv2*.pyd','cv2*.so') for p in Path(file).parent.glob(pattern)}
        result[name]=item
    except Exception as exc:
        result[name]={'status':'unavailable','reason':type(exc).__name__}
print(json.dumps(result))
''', timeout=90)


def capture(root, selected, include_ros=False, include_gpu=False, image_file=None, include_python=False):
    packages = inventory()
    feature_records, conflicts = features(selected,packages)
    return {'schema':SCHEMA,'captured_at_utc':datetime.now(timezone.utc).isoformat(),
            'repository':repository(root), 'source':sources(root),
            'python':{'implementation':platform.python_implementation(),'version':platform.python_version(),
                      'cache_tag':sys.implementation.cache_tag,'bits':struct.calcsize('P')*8,
                      'virtual_environment':sys.prefix!=sys.base_prefix,
                      'system_site_packages':bool(sys.prefix!=sys.base_prefix and
                          (Path(sys.prefix)/'pyvenv.cfg').is_file() and
                          re.search(r'include-system-site-packages\s*=\s*true', (Path(sys.prefix)/'pyvenv.cfg').read_text(encoding='utf-8'),re.I)),
                      'packages':packages},
            'host':{'os':platform.system(),'release':platform.release(),'architecture':platform.machine(),
                    'cpu':platform.processor(),'logical_cpus':os.cpu_count()},
            'features':feature_records, 'opencv_distribution_conflict':conflicts,
            'python_runtime_probe':python_probe() if include_python else {'status':'not_requested'},
            'ros':ros_probe() if include_ros else {'status':'not_requested','native_bag_validation':'not_run'},
            'gpu':gpu_probe() if include_gpu else {'status':'not_requested','model_validation':'not_run'},
            'images':images(image_file),
            'validation':{'status':'not_run','note':'Inventory only; attach matching test or experiment evidence.'},
            'reconstruction':{'status':'inventory_not_lockfile','wheel_hashes':'not_recorded',
                              'direct_sources_redacted':True,'fresh_install_validation':'not_run'}}


def write_capture(target, record):
    # Refuse to overwrite an earlier observation, including its associated package snapshot.
    target.mkdir(parents=True,exist_ok=False)
    (target/'environment.json').write_text(json.dumps(record,ensure_ascii=True,indent=2)+'\n',encoding='utf-8',newline='\n')
    pins = ['# Installed metadata snapshot, not an installer lockfile or a native/GPU validation.']
    for item in record['python']['packages']:
        if len(item['versions'])!=1 or item['direct_source']:
            pins.append('# '+item['name']+': ambiguous versions or redacted direct source; see environment.json')
        else:
            pins.append(item['name']+'=='+item['versions'][0])
    (target/'python-packages.txt').write_text('\n'.join(pins)+'\n',encoding='utf-8',newline='\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='New output directory; never overwritten')
    parser.add_argument('--feature',action='append',choices=sorted(FEATURES),default=[])
    parser.add_argument('--ros',action='store_true',help='Probe sourced native ROS/package manifests and registered readers')
    parser.add_argument('--gpu',action='store_true',help='Probe nvidia-smi and import torch; no weights or inference')
    parser.add_argument('--python-runtimes',action='store_true',help='Import numeric/image libraries and hash decoder binaries; no GUI or inference')
    parser.add_argument('--images',type=Path,help='Previously captured sanitized container/image JSON metadata')
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    selected = args.feature or (['api'] if (root/'api').is_dir() else ['analysis'])
    try:
        if args.output.exists():
            raise ValueError('Output already exists; choose a fresh directory')
        record = capture(root,selected,args.ros,args.gpu,args.images,args.python_runtimes)
        write_capture(args.output,record)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        print('Environment capture failed: '+str(exc),file=sys.stderr)
        return 2
    missing = [name for name,feature in record['features'].items() if feature['selected'] and (feature['missing'] or feature['ambiguous_versions'])]
    print('Environment captured; validation not run. Missing/ambiguous selected features: '+(', '.join(missing) or 'none'))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

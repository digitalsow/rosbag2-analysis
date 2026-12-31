"""Pure profile resolution shared with Studio; no ROS, plotting or HTTP imports."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
import yaml

DIRECTORY = Path(__file__).resolve().parents[2] / 'config' / 'profiles'
ADAPTERS = {'identity', 'model_gps', 'model_pose', 'pixhawk_imu'}


def load_profiles(directory=DIRECTORY):
    directory = Path(directory)
    base = yaml.safe_load((directory / 'base.yaml').read_text(encoding='utf-8'))
    profiles = {}
    for path in sorted(directory.glob('*.yaml')):
        if path.name == 'base.yaml':
            continue
        override = yaml.safe_load(path.read_text(encoding='utf-8'))
        profile = {**deepcopy(base), **override}
        profile['roles'] = deepcopy(base['roles'])
        for role, value in override.get('roles', {}).items():
            profile['roles'][role] = {**profile['roles'].get(role, {}), **value}
        identifier = profile.get('id')
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', identifier) or identifier in profiles:
            raise ValueError('Recording profiles require unique lowercase IDs')
        if profile.get('schema') != 'recording_profile_v1' or profile.get('plot_adapter') not in ('standard', 'model_ship'):
            raise ValueError('Unsupported recording profile schema or plot adapter')
        for role in profile['roles'].values():
            if role.get('group') not in ('gps', 'odom', 'motors', 'wind', 'camera', 'lidar', 'map') or not role.get('canonical', '').startswith('/'):
                raise ValueError('Invalid recording profile role')
            for source in role.get('sources', []):
                if (not source.get('topic', '').startswith('/') or not isinstance(source.get('type'), str)
                        or source.get('adapter', 'identity') not in ADAPTERS):
                    raise ValueError('Invalid recording profile source')
        profile['revision'] = sha256((directory / 'base.yaml').read_bytes() + path.read_bytes()).hexdigest()
        profiles[identifier] = profile
    return profiles


def topic_inventory(value):
    """Accept raw API metadata or the Studio catalog's small topic records."""
    entries = value.get('topics_with_message_count', value.get('topics', [])) if isinstance(value, dict) else value
    result = {}
    for item in entries:
        source = item.get('topic_metadata', item)
        name, kind = source.get('name'), source.get('type', '')
        if isinstance(name, str) and isinstance(kind, str) and item.get('message_count', item.get('count', 1)) != 0:
            result[name] = kind.replace('/msg/', '/')
    return result


def bind_roles(profile, inventory):
    available = topic_inventory(inventory)
    roles = {}
    for name, role in profile['roles'].items():
        for source in role.get('sources', []):
            kind = available.get(source['topic'])
            if kind is not None and (source['type'] == '*' or source['type'].replace('/msg/', '/') == kind):
                roles[name] = {**role, **source, 'type': kind, 'adapter': source.get('adapter', 'identity')}
                roles[name].pop('sources', None)
                break
    return roles


def resolve_profile(inventory, selection='auto', *, bag='', assignments=None, profiles=None):
    profiles = load_profiles() if profiles is None else profiles
    if not isinstance(selection, str) or selection not in ('auto', *profiles):
        raise ValueError('Unknown recording profile; select auto or a registered profile ID')
    roles = {key: bind_roles(profile, inventory) for key, profile in profiles.items()}
    candidates = [key for key, profile in profiles.items() if any(role in roles[key] for role in profile.get('identify_roles', []))]
    assigned = (assignments or {}).get(bag) if selection == 'auto' else None
    identifier = selection if selection != 'auto' else assigned or (candidates[0] if len(candidates) == 1 else None)
    if identifier and identifier not in profiles:
        raise ValueError('Recording assignment refers to an unknown profile ID')
    if identifier:
        return {**deepcopy(profiles[identifier]), 'roles': roles[identifier], 'status': 'resolved', 'candidates': candidates,
                'selection': 'manual' if selection != 'auto' else 'assigned' if assigned else 'automatic'}
    return dict(status='ambiguous' if candidates else 'unknown', candidates=candidates,
                reason='Select a recording profile: multiple profiles match.' if candidates else 'Select a recording profile: no profile matches the topic names and ROS types.')


def validate_selection(cfg):
    profiles = load_profiles()
    if cfg.get('recording_profile', 'auto') not in ('auto', *profiles):
        raise ValueError('Unknown recording_profile')
    assignments = cfg.get('profile_assignments', {})
    if not isinstance(assignments, dict) or any(not isinstance(key, str) or value not in profiles for key, value in assignments.items()):
        raise ValueError('profile_assignments must map exact recording identities to registered profile IDs')

"""Local transport limits and source-rate controls, without playback throttling."""

from src.core.pipeline_result import OperationError

LIDAR_TRANSPORT_LIMITS = {
    'batch_max_frames': (8, 1, 32),
    'batch_max_bytes': (33554432, 4096, 67108864),
    'prefetch_batches': (2, 1, 4),
}

# Shared with the Tk editor without importing Tk in validation/tests.
SENSOR_NUMERIC_OPTIONS = (
    ('camera', 'prefetch_pages', 2, int),
    ('camera', 'page_max_frames', 128, int),
    ('camera', 'page_max_bytes', 16777216, int),
    ('camera', 'window_seconds', 30, int),
    ('lidar', 'batch_max_frames', 8, int),
    ('lidar', 'batch_max_bytes', 33554432, int),
    ('lidar', 'prefetch_batches', 2, int),
)


def lidar_transport_options(cfg):
    value = cfg.get('lidar', {})
    result = {}
    for name, (default, low, high) in LIDAR_TRANSPORT_LIMITS.items():
        number = value.get(name, default)
        if type(number) is not int or not low <= number <= high:
            raise OperationError('invalid_config', f'lidar.{name}: ganze Zahl von {low} bis {high} erforderlich')
        result[name] = number
    return result



def source_rate(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {'count', 'unit'}
            or type(value['count']) is not int or not 1 <= value['count'] <= 1_000_000_000
            or not isinstance(value['unit'], str) or value['unit'] not in ('s','min','h')):
        raise OperationError('invalid_config', 'Quellrate: Anzahl 1–1000000000 und Einheit s, min oder h erforderlich')
    return dict(value)


def source_bin(stamp, rate, origin):
    return (int(stamp)-origin)*rate['count'] // {'s':1000000000,'min':60000000000,'h':3600000000000}[rate['unit']]

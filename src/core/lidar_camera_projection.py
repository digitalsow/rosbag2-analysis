"""Frozen camera-specific Razzouk projections into original distorted pixels.

Raw sensor XYZ -> camera XYZ -> OpenCV K/D projection, as in the fusion
diagnostic. No rectification, guessed scaling, URDF transform or shared matrix.
"""
from pathlib import Path

import cv2
import numpy as np
import yaml

from src.core.pipeline_result import OperationError
from src.core.observability import measure

PROFILE = Path(__file__).resolve().parents[2] / 'config/plot_sub_configs/camera_lidar_overlay.yaml'


def load_profile(path=PROFILE):
    with path.open(encoding='utf-8') as stream:
        profile = yaml.safe_load(stream)
    for key, shape in (('intrinsics', (3, 3)), ('distortion', (5,)), ('lidar_to_camera', (4, 4))):
        matrix = np.asarray(profile[key], dtype=np.float64)
        if matrix.shape != shape or not np.isfinite(matrix).all():
            raise OperationError('invalid_config', f'Invalid overlay calibration: {key}')
    rotation = np.asarray(profile['lidar_to_camera'])[:3, :3]
    if (not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-5)
            or not np.isclose(np.linalg.det(rotation), 1, atol=1e-5)
            or not np.allclose(np.asarray(profile['lidar_to_camera'])[3], [0,0,0,1])
            or profile.get('image_size') != [640, 480]):
        raise OperationError('invalid_config', 'Invalid overlay rigid transform or image size')
    for key, low, high in (('max_points', 1, 500000), ('point_radius', 1, 8)):
        if type(profile.get(key)) is not int or not low <= profile[key] <= high:
            raise OperationError('invalid_config', f'Invalid overlay setting: {key}')
    if not 0 < profile['color_distance_m'] < float('inf'):
        raise OperationError('invalid_config', 'Invalid overlay color range')
    pairs = profile.get('pairs')
    if (not isinstance(pairs, dict) or not pairs or
            any(not isinstance(t, str) or not t.startswith('/') for pair in pairs.items() for t in pair)
            or len(set(pairs.values())) != len(pairs)):
        raise OperationError('invalid_config', 'Overlay pairs must map unique camera topics to unique LiDAR topics')
    return profile


def load_profiles():
    """Bind every camera to its own frozen runtime calibration, without YOLO imports."""
    primary = load_profile()
    additional = primary.get('additional_profiles', [])
    if not isinstance(additional, list) or any(not isinstance(name,str) for name in additional):
        raise OperationError('invalid_config', 'Invalid additional overlay profile list')
    profiles = [primary]
    for name in additional:
        path = (PROFILE.parent/name).resolve()
        if not path.is_relative_to(PROFILE.parent.resolve()):
            raise OperationError('invalid_config', 'Overlay profiles must stay inside the calibration directory')
        profiles.append(load_profile(path))
    cameras = {}
    for profile in profiles:
        for camera in profile['pairs']:
            if camera in cameras:
                raise OperationError('invalid_config', 'Duplicate overlay calibration for '+camera)
            cameras[camera] = profile
    return cameras


class LidarCameraProjection:
    def __init__(self, profile):
        self.profile = profile
        self.k = np.asarray(profile['intrinsics'], dtype=np.float64)
        self.d = np.asarray(profile['distortion'], dtype=np.float64)
        self.transform = np.asarray(profile['lidar_to_camera'], dtype=np.float64)

    def render(self, pixels, xyz):
        """Return original RGB pixels with this camera's points; empty clouds are valid."""
        if pixels.ndim == 2:
            pixels = cv2.cvtColor(pixels, cv2.COLOR_GRAY2RGB)
        elif pixels.shape[2] == 4:
            pixels = pixels[:, :, :3]
        height, width = pixels.shape[:2]
        if [width, height] != self.profile['image_size']:
            raise OperationError('calibration_size_mismatch', self.profile['calibration']+' requires the original 640x480 camera image')
        image = pixels.copy()
        xyz = np.asarray(xyz, dtype=np.float64)
        if xyz.ndim != 2 or xyz.shape[1] != 3:
            raise OperationError('invalid_data', 'Overlay requires Nx3 sensor-frame XYZ')
        count = len(xyz)
        finite = xyz[np.isfinite(xyz).all(axis=1)]
        step = max(1, (len(finite) + self.profile['max_points'] - 1) // self.profile['max_points'])
        sampled = finite[::step]
        with measure('overlay.transform'):
            camera = sampled @ self.transform[:3, :3].T + self.transform[:3, 3]
        with measure('overlay.project'):
            camera = camera[camera[:, 2] > 1e-6]
            uv = (cv2.projectPoints(camera, np.zeros(3), np.zeros(3), self.k, self.d)[0].reshape(-1, 2)
                  if len(camera) else np.empty((0, 2)))
        # Filter in float before rounding/casting: corrupted/extreme XYZ must
        # never overflow an integer pixel index or become an invented point.
        inside = (np.isfinite(uv).all(axis=1) & (uv[:, 0] >= 0) & (uv[:, 0] < width-.5)
                  & (uv[:, 1] >= 0) & (uv[:, 1] < height-.5))
        uv, distances = uv[inside], np.linalg.norm(camera[inside], axis=1)
        intensities = np.clip(distances / self.profile['color_distance_m'] * 255, 0, 255).astype(np.uint8)
        if len(uv):
            # OpenCV's colormap is BGR; the camera viewer uses RGB throughout.
            colors = cv2.applyColorMap(intensities.reshape(-1, 1), cv2.COLORMAP_JET)[:, 0, ::-1]
            with measure('overlay.draw'):
                for point, color in zip(np.rint(uv).astype(int), colors):
                    cv2.circle(image, tuple(point), self.profile['point_radius'], tuple(map(int, color)), -1)
        return image, dict(input_points=count, finite_points=len(finite), sampled_points=len(sampled),
                           projected_points=len(uv), empty=count == 0)

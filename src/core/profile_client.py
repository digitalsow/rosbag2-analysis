"""Bridge recorded profile sources to the existing calculation namespaces."""
from types import SimpleNamespace
import pandas as pd
from src.core.pipeline_result import OperationError
from src.core.recording_profiles import resolve_profile, bind_roles, load_profiles
from src.utils.topic_utils import set_topic_frame


class ProfileClient:
    recording_profile = None

    def configure_recording_profile(self, cfg, inventory, post_inventory=None):
        if 'recording_profile' not in cfg:
            return None  # Older run files keep their established Boris topic contract.
        profiles = load_profiles()
        profile = resolve_profile(inventory, cfg['recording_profile'], bag=self._bag_directory,
                                  assignments=cfg.get('profile_assignments'), profiles=profiles)
        if profile['status'] != 'resolved':
            raise OperationError('invalid_config', profile['reason'])
        # Studio freezes the resolved ID before dispatch. Rebinding the topics
        # against that ID must not turn automatic decisions into manual ones.
        if 'recording_profile_selection' in cfg:
            selection = cfg['recording_profile_selection']
            if selection not in ('manual', 'automatic', 'assigned') or cfg['recording_profile'] == 'auto':
                raise OperationError('invalid_config', 'Invalid frozen recording profile selection')
            profile['selection'] = selection
        self.recording_profile = profile
        self._profile_inventory = inventory
        self._profile_post_roles = bind_roles(profiles[profile['id']], inventory if post_inventory is None else post_inventory)
        cfg.setdefault('map', {})['datasource'] = profile['map_datasource']
        if cfg.get('camera', {}).get('lidar_overlay') and not profile['calibrations']:
            raise OperationError('invalid_config', 'The selected recording profile has no camera/LiDAR calibration')
        self._profile_defaults(cfg)
        return {key: profile[key] for key in ('id', 'label', 'revision', 'selection', 'calibrations', 'roles')}

    def _profile_defaults(self, cfg):
        for group, section, field in [('camera', 'camera', 'topics'), ('lidar', 'lidar', 'point_topics')]:
            if not cfg.setdefault(section, {}).get(field):
                cfg[section][field] = list(dict.fromkeys(r['topic'] for r in self.recording_profile['roles'].values() if r['group'] == group))
        self._lidar_options['point_topics'] = cfg.get('lidar', {}).get('point_topics', [])

    def profile_tables(self, group, start, stop):
        from src.core.imu_source import adapt_imu_frame
        from src.core.gnss_options import thin_positions
        roles = self._profile_post_roles if group == 'odom' else self.recording_profile['roles']
        chosen = {name: role for name, role in roles.items() if role['group'] == group}
        if group == 'gps' and self._gnss_position_only:
            chosen = {name: role for name, role in chosen.items() if name == 'position'}
        if group == 'gps' and 'position' not in chosen:
            raise OperationError('missing_gnss_topic', 'The selected recording profile has no recorded GNSS position source')
        if group == 'gps' and self.imu_topic and not self._gnss_position_only:
            from src.core.recording_profiles import topic_inventory
            available = topic_inventory(self._profile_inventory)
            if self.imu_topic not in available:
                raise OperationError('missing_data', 'Selected IMU source is absent from this recording')
            for name in ('imu', 'imu_raw'):
                canonical = '/gnss_heck/' + name
                chosen[name] = dict(group='gps', canonical=canonical, topic=self.imu_topic, adapter='pixhawk_imu')
        if not chosen:
            raise OperationError('missing_data', f'No {group} sources are available in the selected recording profile')
        topics = list(dict.fromkeys(role['topic'] for role in chosen.values()))
        params = dict(bag_directory=self._table_bag(post_processed=group == 'odom'), start_date=start, end_date=stop, topics=','.join(topics))
        if group == 'odom':
            params['post_processed'] = 'True'
        raw = self.normalize_fetched_timestamps(self._get_topic_tables('/download_topic_data', params=params, timeout=self.export_timeout_s))
        result = SimpleNamespace()
        for role in chosen.values():
            frame = self._profile_frame(raw, role['topic'])
            if frame.empty:
                continue
            adapter = role['adapter']
            required_field = {
                'px4_msgs/SensorGps': 'fix_type', 'px4_msgs/VehicleGlobalPosition': 'lat',
                'px4_msgs/VehicleOdometry': 'q', 'px4_msgs/VehicleAttitude': 'q',
                'px4_msgs/SensorCombined': 'gyro_rad', 'px4_msgs/VehicleCommand': 'command',
                'servo_feedback/ServoFeedback': 'radians',
            }.get(role.get('type'))
            if required_field and required_field not in frame:
                raise OperationError('missing_data', f"{role['topic']} lacks {required_field}. "
                                     f"Check the API decoder and recorded definition for {role['type']}.")
            if adapter in ('model_gps', 'model_pose'):
                from addons.local_model_ship.adapters import ModelAdapters
                adapt = ModelAdapters._adapt_gps_row if adapter == 'model_gps' else ModelAdapters._adapt_pose_row
                # Choose the existing schema adapter by declared ROS type;
                # a renamed PX4 topic still has the same message schema.
                schema_topic = {'px4_msgs/SensorGps': '/fmu/out/vehicle_gps_position',
                    'px4_msgs/VehicleGlobalPosition': '/fmu/out/vehicle_global_position',
                    'px4_msgs/VehicleOdometry': '/fmu/out/vehicle_odometry',
                    'px4_msgs/VehicleAttitude': '/fmu/out/vehicle_attitude'}.get(role.get('type'), role['topic'])
                rows = [adapt(schema_topic, row) for row in frame.to_dict('records')]
                if adapter == 'model_gps' and all(row is None for row in rows):
                    # Preserve the recorded fields for diagnosis, separately from
                    # usable positions. IMU and pose may still be fully usable.
                    reason = f"{role['topic']}: no valid coordinates in {len(frame)} samples"
                    if role['type'] == 'px4_msgs/SensorGps':
                        fixes = pd.to_numeric(frame['fix_type'], errors='coerce')
                        reason += f", {int(fixes.ge(3).sum())} with fix_type >= 3"
                    set_topic_frame(result, role['canonical'] + '_rejected', frame)
                    frame = pd.DataFrame(columns=['latitude', 'longitude', 'bag_timestamp_ns'])
                    frame.attrs['position_error'] = reason
                else:
                    frame = pd.DataFrame([row for row in rows if row is not None])
                if adapter == 'model_gps':
                    frame.attrs['position_input_rows'] = len(rows)
            elif adapter == 'pixhawk_imu':
                frame = adapt_imu_frame(frame, '/fmu/out/sensor_combined' if role.get('type')=='px4_msgs/SensorCombined' else role['topic'])
            set_topic_frame(result, role['canonical'], frame)
        if group == 'gps':
            return thin_positions(result, self._gnss_options, position_only=self._gnss_position_only)
        if group == 'motors' and self.recording_profile['plot_adapter'] == 'model_ship':
            from addons.local_model_ship.adapters import adapt_model_motors
            model = getattr(result, 'model', SimpleNamespace())
            adapted = adapt_model_motors(*(getattr(model, key, pd.DataFrame()) for key in ('command', 'steering_feedback_bb', 'steering_feedback_sb')))
            if hasattr(model, 'pods'):
                adapted.model.pods = model.pods
            return adapted
        return result

    @staticmethod
    def _profile_frame(root, topic):
        for part in topic.strip('/').split('/'):
            root = getattr(root, part, None)
        return root.copy() if isinstance(root, pd.DataFrame) else pd.DataFrame()

    def profile_source(self, role, *, post=False, required=True, ros_type=None):
        roles = self._profile_post_roles if post else self.recording_profile['roles']
        source = roles.get(role)
        if required and not source:
            raise OperationError('missing_data', 'The recording profile has no source for '+role)
        if source and ros_type and source['type'] != ros_type.replace('/msg/', '/'):
            raise OperationError('unsupported_source', 'This server-side export requires '+ros_type+' for '+role)
        return source['topic'] if source else None

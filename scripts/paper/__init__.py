"""Offline replays for Multisensor Data Post-Processing for Maritime Robotics."""


def require_checks():
    if not __debug__:
        raise SystemExit("Run the study with assertions enabled (without -O).")

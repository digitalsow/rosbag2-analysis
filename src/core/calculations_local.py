"""Compatibility entry points for the local analysis workflow."""
import logging

import numpy as np

from src.core.calculations import motor_main_func as motor_main_func

logger = logging.getLogger(__name__)


def anemometer_main_func(calculated_scalars, calculated_vectors, anemometer_data):
    """Report input availability without dumping the compass measurements."""
    compass = anemometer_data.compass
    logger.debug("Anemometer input: compass_available=%s", compass is not None)
    return calculated_scalars, calculated_vectors


def text_zu_array(s):
    """Parse a bracketed, whitespace-separated list of measurements."""
    return np.array(s.strip("[]").split(), dtype=float)

"""IEC 60076-7 steady-state hot-spot and insulation ageing, with typical ONAN parameters.

Adequate for synthetic data, not for engineering decisions.
"""

import numpy as np

TOP_OIL_RISE_C = 55.0
HOT_SPOT_GRADIENT_C = 23.0
OIL_EXPONENT_2X = 1.6  # x = 0.8
WINDING_EXPONENT_Y = 1.6
REFERENCE_HOT_SPOT_C = 98.0


def hot_spot_c(load_factor: np.ndarray, ambient_c: np.ndarray) -> np.ndarray:
    return (
        ambient_c
        + TOP_OIL_RISE_C * load_factor**OIL_EXPONENT_2X
        + HOT_SPOT_GRADIENT_C * load_factor**WINDING_EXPONENT_Y
    )


def relative_ageing_rate(hot_spot: np.ndarray) -> np.ndarray:
    return 2.0 ** ((hot_spot - REFERENCE_HOT_SPOT_C) / 6.0)


def ambient_half_hours(min_temp: np.ndarray, max_temp: np.ndarray) -> np.ndarray:
    """A daily temperature curve peaking mid-afternoon. Rows are cells, columns are half-hours."""
    slots = np.arange(48)[None, :]
    mean = ((min_temp + max_temp) / 2)[:, None]
    swing = ((max_temp - min_temp) / 2)[:, None]
    return mean + swing * np.cos(2 * np.pi * (slots - 29) / 48)

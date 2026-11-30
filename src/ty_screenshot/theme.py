"""Accent colours shared by the Qt controls and the scRGB overlays."""
import numpy as np

from .color import srgb_decode


ACCENT_RGB = (77, 196, 255)
ACCENT = "#%02X%02X%02X" % ACCENT_RGB
ACCENT_HOVER = "#A4E2FF"
ACCENT_PRESSED = "#409AC3"
ACCENT_LINEAR = srgb_decode(np.array(ACCENT_RGB, dtype=np.float32) / 255)

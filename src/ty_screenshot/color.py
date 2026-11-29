"""Color math. RGB arrays are float32, D65, full range; luminance is absolute nits.

scRGB 1.0 = 80 nits. PQ 1.0 = 10,000 nits. No implicit tone mapping.
"""
from enum import StrEnum

import numpy as np


class Mode(StrEnum):
    SDR = "SDR"
    HDR = "HDR"


# Derive the transform from the normative chromaticities, rather than rounded LUTs.
def _rgb_to_xyz(primaries):
    xy = np.asarray(primaries, dtype=np.float64)
    columns = np.stack((xy[:, 0] / xy[:, 1], np.ones(3),
                        (1 - xy.sum(axis=1)) / xy[:, 1]))
    white = np.array([0.3127 / 0.3290, 1, (1 - 0.3127 - 0.3290) / 0.3290])
    return columns @ np.diag(np.linalg.solve(columns, white))


REC709_XYZ = _rgb_to_xyz(((.64, .33), (.30, .60), (.15, .06)))
REC2020_XYZ = _rgb_to_xyz(((.708, .292), (.170, .797), (.131, .046)))
TO_2020 = np.linalg.solve(REC2020_XYZ, REC709_XYZ).astype(np.float32)
TO_709 = np.linalg.inv(TO_2020).astype(np.float32)
M1, M2 = 2610 / 16384, 2523 / 32
C1, C2, C3 = 3424 / 4096, 2413 / 128, 2392 / 128


def _finite(rgb, dtype=np.float32):
    value = np.asarray(rgb, dtype=dtype)
    if not np.isfinite(value).all():
        raise ValueError("RGBデータに NaN または無限大が含まれています。")
    return value


def srgb_encode(linear):
    x = np.clip(_finite(linear), 0, 1)
    return np.where(x <= .0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - .055)


def srgb_decode(encoded):
    x = np.clip(_finite(encoded), 0, 1)
    return np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)


def pq_encode_nits(nits):
    y = (np.clip(_finite(nits), 0, 10000) / 10000) ** M1
    return ((C1 + C2 * y) / (1 + C3 * y)) ** M2


def pq_decode_nits(encoded, *, dtype=np.float32):
    p = np.clip(_finite(encoded, dtype), 0, 1) ** (1 / M2)
    return 10000 * (np.maximum(p - C1, 0) / (C2 - C3 * p)) ** (1 / M1)


def white_nits(raw_sdr_white_level):
    if raw_sdr_white_level <= 0:
        raise ValueError("SDRWhiteLevel は正の値が必要です。")
    return float(raw_sdr_white_level) * .08


def capture_to_edit(scrgb, mode, capture_white_nits=80.0):
    rgb = _finite(scrgb)
    if mode == Mode.SDR:
        white = np.asarray(capture_white_nits, dtype=np.float32)
        if not np.isfinite(white).all() or np.any(white <= 0):
            raise ValueError("キャプチャ元のSDR白レベルが不正です。")
        if white.ndim == 2:
            white = white[..., None]
        return srgb_encode(np.clip(rgb / (white / 80), 0, 1))
    # 0.8 normalizes to 100-nit units; multiplying by 100 yields nits.
    return pq_encode_nits((rgb @ TO_2020.T) * 80)


def edit_to_display(encoded, mode, display_white_nits=80.0):
    if mode == Mode.SDR:
        if not np.isfinite(display_white_nits) or display_white_nits <= 0:
            raise ValueError("表示先のSDR白レベルが不正です。")
        return srgb_decode(encoded) * (display_white_nits / 80)
    return (pq_decode_nits(encoded) @ TO_709.T) / 80


def quantize(encoded, depth):
    if depth not in (8, 10, 16):
        raise ValueError("Unsupported bit depth")
    return np.rint(np.clip(_finite(encoded), 0, 1) * ((1 << depth) - 1)).astype(
        np.uint8 if depth == 8 else np.uint16)


def clipped_components(scrgb):
    """Number of BT.2020 components outside the representable PQ interval."""
    rgb = _finite(scrgb) @ TO_2020.T * 80
    return int(np.count_nonzero((rgb < -1e-4) | (rgb > 10000.001)))

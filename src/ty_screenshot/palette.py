"""Absolute D65 colour selection and constant-chromaticity brightness adjustment."""
from functools import lru_cache
import numpy as np

from .color import Mode, REC709_XYZ, REC2020_XYZ, M1, M2, C1, C2, C3

# Solid patch centres sampled from the user's reference, interpreted as sRGB.
PALETTE = (
    ("白", (255,255,255)), ("グレー", (164,164,164)),
    ("赤", (232,8,8)), ("青", (25,156,244)),
    ("黒", (0,0,0)), ("濃いグレー", (68,68,68)),
    ("緑", (96,196,71)), ("黄", (251,223,27)),
)
_INV_709, _INV_2020 = np.linalg.inv(REC709_XYZ), np.linalg.inv(REC2020_XYZ)
_PALETTE_TO_2020 = _INV_2020 @ REC709_XYZ


def _matrix(mode):
    return REC2020_XYZ if mode == Mode.HDR else REC709_XYZ


def decode_colour(codes, mode, white_nits):
    v = np.asarray(codes,dtype=np.float64)/255
    if not np.isfinite(v).all() or np.any((v<0)|(v>1)):
        raise ValueError("色の値は0～255の有限値で指定してください。")
    if mode == Mode.HDR:
        p = v**(1/M2)
        return 10000*(np.maximum(p-C1,0)/(C2-C3*p))**(1/M1)
    return np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)*white_nits


def encode_colour(rgb, mode, white_nits):
    if mode == Mode.HDR:
        p = (np.maximum(rgb,0)/10000)**M1
        return tuple(255*((C1+C2*p)/(1+C3*p))**M2)
    v = np.maximum(rgb,0)/white_nits
    return tuple(255*np.where(v<=.0031308,12.92*v,1.055*v**(1/2.4)-.055))


def _palette_rgb(codes, mode, white_nits):
    rgb = decode_colour(codes, Mode.SDR, white_nits)
    return np.clip(rgb @ _PALETTE_TO_2020.T, 0, 10000) if mode == Mode.HDR else rgb


@lru_cache(maxsize=16)
def default_hdr_colour(codes, white_nits):
    """Encode an sRGB palette colour at the display's SDR white level."""
    return encode_colour(_palette_rgb(codes, Mode.HDR, white_nits), Mode.HDR, white_nits)


def preview_srgb(codes, mode, white_nits):
    """SDR-only UI representation; the actual preview uses an FP16 swapchain."""
    rgb = decode_colour(codes,mode,white_nits) @ _matrix(mode).T @ _INV_709.T
    # Scale bright HDR colours as a unit before clipping out-of-sRGB channels.
    # Clipping each channel at SDR white would turn many chromatic colours white.
    if mode == Mode.HDR:
        rgb *= white_nits / max(white_nits, float(rgb.max()))
    return np.clip(encode_colour(rgb,Mode.SDR,white_nits),0,255)


class ColourChoice:
    def __init__(self, codes, mode, white_nits):
        if not np.isfinite(white_nits) or white_nits<=0:
            raise ValueError("SDR白レベルが不正です。")
        self.mode, self.white_nits = Mode(mode), float(white_nits)
        self.matrix = _matrix(mode)
        self.limit = 10000 if mode == Mode.HDR else white_nits
        self.codes = tuple(codes)  # Opening and accepting must not quantize old colours.
        self.rgb = decode_colour(codes,mode,white_nits)
        self._anchor()

    def _anchor(self):
        self.base_white_equivalent = self.white_equivalent_luminance
        # Black has no chromaticity. When starting from black, brighten toward D65.
        self.rgb_ratios = self.rgb / self.base_white_equivalent if self.base_white_equivalent else np.ones(3)
        self.base_codes = preview_srgb(self.codes, self.mode, self.white_nits)

    def set_srgb(self, codes):
        self.rgb = _palette_rgb(codes, self.mode, self.white_nits)
        self.codes = encode_colour(self.rgb,self.mode,self.white_nits)
        self._anchor()
        self.base_codes = np.array(codes,dtype=np.float64)

    def set_white_equivalent_luminance(self, nits):
        # Scaling all linear RGB channels equally scales X, Y and Z equally,
        # preserving x = X/(X+Y+Z) and y = Y/(X+Y+Z) for every nonzero level.
        level = float(np.clip(nits, 0, self.limit))
        self.rgb = self.rgb_ratios * level
        self.codes = encode_colour(self.rgb, self.mode, self.white_nits)

    @property
    def luminance(self):
        return float(self.rgb @ self.matrix[1])

    @property
    def white_equivalent_luminance(self):
        """Y of (max RGB, max RGB, max RGB), using linear absolute RGB.

        HDR RGB is BT.2020 after PQ decoding; SDR RGB is linear BT.709 scaled
        by display SDR white. D65 RGB matrices have Y weights summing to one.
        """
        return float(self.rgb.max())

    @property
    def scrgb(self):
        return self.rgb @ self.matrix.T @ _INV_709.T / 80

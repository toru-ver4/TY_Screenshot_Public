"""Absolute D65 colour selection and hue-preserving Jzazbz brightness adjustment.

Safdar 2017 equations; absolute XYZ is in cd/m² (no implicit 203-nit scale).
Reference: https://www.w3.org/TR/2026/WD-css-color-hdr-1-20261008/#jzazbz
"""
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
_LMS = np.array([[.41478972,.579999,.0146480],
                 [-.2015100,1.120649,.0531008],[-.0166008,.264800,.6684799]])
_OPP = np.array([[.5,.5,0],[3.524,-4.066708,.542708],[.199076,1.096799,-1.295875]])
_LMS_INV, _OPP_INV = np.linalg.inv(_LMS), np.linalg.inv(_OPP)
_INV_709, _INV_2020 = np.linalg.inv(REC709_XYZ), np.linalg.inv(REC2020_XYZ)
_PALETTE_TO_2020 = _INV_2020 @ REC709_XYZ
_D, _D0 = -.56, 1.6295499532821566e-11


def _spow(x, exponent):
    return np.sign(x) * np.abs(x) ** exponent


def xyz_to_jzazbz(xyz):
    xyz = np.asarray(xyz,dtype=np.float64)
    x,y,z = np.moveaxis(xyz,-1,0)
    modified = np.stack((1.15*x-.15*z, .66*y+.34*x, z),axis=-1)
    lms = modified @ _LMS.T
    p = _spow(lms/10000,M1)
    encoded = _spow((C1+C2*p)/(1+C3*p),1.7*M2)
    opponent = encoded @ _OPP.T
    iz = opponent[...,0]
    result = opponent.copy()
    result[...,0] = (1+_D)*iz/(1+_D*iz)-_D0
    return result


def jzazbz_to_xyz(jab):
    opponent = np.array(jab,dtype=np.float64,copy=True)
    j = opponent[...,0]+_D0
    opponent[...,0] = j/(1+_D-_D*j)
    encoded = opponent @ _OPP_INV.T
    p = _spow(encoded,1/(1.7*M2))
    lms = 10000*_spow((p-C1)/(C2-C3*p),1/M1)
    modified = lms @ _LMS_INV.T
    xp,yp,z = np.moveaxis(modified,-1,0)
    x = (xp+.15*z)/1.15
    y = (yp-.34*x)/.66
    return np.stack((x,y,z),axis=-1)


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
    return np.clip(encode_colour(np.clip(rgb,0,white_nits),Mode.SDR,white_nits),0,255)


@lru_cache(maxsize=16)
def max_lightness(mode, white_nits):
    inverse = _INV_2020 if mode == Mode.HDR else _INV_709
    limit = 10000 if mode == Mode.HDR else white_nits
    low, high = 0., 1.1
    for _ in range(52):
        middle = (low+high)/2
        rgb = jzazbz_to_xyz([middle,0,0]) @ inverse.T
        if np.isfinite(rgb).all() and np.all(rgb>=-1e-9) and np.all(rgb<=limit):
            low = middle
        else:
            high = middle
    return low


class ColourChoice:
    def __init__(self, codes, mode, white_nits):
        if not np.isfinite(white_nits) or white_nits<=0:
            raise ValueError("SDR白レベルが不正です。")
        self.mode, self.white_nits = Mode(mode), float(white_nits)
        self.matrix = _matrix(mode)
        self.inverse = _INV_2020 if mode == Mode.HDR else _INV_709
        self.limit = 10000 if mode == Mode.HDR else white_nits
        self.codes = tuple(codes)  # Opening and accepting must not quantize old colours.
        self.rgb = decode_colour(codes,mode,white_nits)
        self._anchor()

    def _anchor(self):
        self.anchor = xyz_to_jzazbz(self.rgb @ self.matrix.T)
        self.jz = float(self.anchor[0])
        self.base_codes = preview_srgb(self.codes,self.mode,self.white_nits)
        # Preserve neutral D65 colours as neutral; hue is undefined for greys.
        self.neutral = np.ptp(self.rgb) <= max(1e-8,float(self.rgb.max())*1e-7)
        self.gamut_reduced = False

    def set_srgb(self, codes):
        self.rgb = _palette_rgb(codes, self.mode, self.white_nits)
        self.codes = encode_colour(self.rgb,self.mode,self.white_nits)
        self._anchor()
        self.base_codes = np.array(codes,dtype=np.float64)

    def set_lightness(self, jz):
        jz = float(np.clip(jz,0,max_lightness(self.mode,self.white_nits)))
        if jz <= 1e-12:
            self.rgb = np.zeros(3)
            self.gamut_reduced = not self.neutral
        elif self.neutral:
            low, high = 0., float(self.limit)
            for _ in range(44):
                level = (low+high)/2
                value = xyz_to_jzazbz(np.full(3,level) @ self.matrix.T)[0]
                if value<jz: low=level
                else: high=level
            self.rgb = np.full(3,(low+high)/2)
            self.gamut_reduced = False
        else:
            def candidate(scale):
                return jzazbz_to_xyz([jz,*(self.anchor[1:]*scale)]) @ self.inverse.T
            def fits(rgb):
                return np.isfinite(rgb).all() and np.all(rgb>=0) and np.all(rgb<=self.limit)
            rgb = candidate(1)
            self.gamut_reduced = not fits(rgb)
            if self.gamut_reduced:
                low, high = 0., 1.
                for _ in range(44):
                    middle = (low+high)/2
                    if fits(candidate(middle)): low=middle
                    else: high=middle
                rgb = candidate(low)
            # Only floating-point epsilon at a gamut boundary is removed here.
            self.rgb = np.clip(rgb,0,self.limit)
        self.jz = float(xyz_to_jzazbz(self.rgb @ self.matrix.T)[0])
        self.codes = encode_colour(self.rgb,self.mode,self.white_nits)

    @property
    def luminance(self):
        return float(self.rgb @ self.matrix[1])

    @property
    def white_equivalent_luminance(self):
        """Y of (max RGB, max RGB, max RGB), using linear absolute RGB.

        HDR RGB is BT.2020 after PQ decoding; SDR RGB is linear BT.709 scaled
        by display SDR white. D65 RGB matrices have Y weights summing to one.
        """
        peak = float(np.max(self.rgb))
        return float(np.full(3,peak) @ self.matrix[1])

    @property
    def scrgb(self):
        return self.rgb @ self.matrix.T @ np.linalg.inv(REC709_XYZ).T / 80

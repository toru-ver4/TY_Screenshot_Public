"""Last-used annotation settings, independent of the open document."""
from math import isfinite

from .color import Mode
from .document import Annotation, DEFAULT_HIGHLIGHTER_OPACITY
from .palette import default_hdr_colour


NUMERIC_LIMITS = {
    "width": (1, 30),
    "font_size": (8, 180),
    "blur_radius": (1, 60),
    "opacity": (0, 1),
}
ALIGNMENTS = {
    "text_horizontal": ("left", "center", "right"),
    "text_vertical": ("top", "center", "bottom"),
}


class ToolSettings:
    def __init__(self, storage=None):
        self.storage = storage
        self.values = {}

    @staticmethod
    def key(kind, field, mode):
        suffix = f"{mode}/color" if field == "color" else field
        return f"drawingTools/{kind}/{suffix}"

    def remember(self, kind, field, value, mode=None):
        key = self.key(kind, field, mode)
        if key in self.values and self.values[key] == value:
            return
        self.values[key] = value
        if self.storage is not None:
            self.storage.setValue(key, list(value) if field == "color" else value)

    def value(self, kind, field, default=None, mode=None):
        key = self.key(kind, field, mode)
        if key not in self.values:
            raw = self.storage.value(key) if self.storage is not None else None
            self.values[key] = self.decode(field, raw)
        value = self.values[key]
        return default if value is None else value

    @staticmethod
    def decode(field, raw):
        if raw is None:
            return None
        try:
            if field == "color":
                if not isinstance(raw, (tuple, list)) or len(raw) != 3:
                    return None
                rgb = tuple(float(component) for component in raw)
                return rgb if all(isfinite(value) and 0 <= value <= 255 for value in rgb) else None
            if field in ALIGNMENTS:
                return raw if raw in ALIGNMENTS[field] else None
            value = float(raw)
            low, high = NUMERIC_LIMITS[field]
            if low <= value <= high:
                return int(value) if field in ("font_size", "blur_radius") else value
        except (ValueError, TypeError, OverflowError):
            return None
        return None

    def draft(self, kind, mode, white_nits, point=(0, 0)):
        annotation = Annotation(kind, point, point)
        if kind == "highlighter":
            annotation.opacity = DEFAULT_HIGHLIGHTER_OPACITY
        for field in (*NUMERIC_LIMITS, *ALIGNMENTS):
            setattr(annotation, field, self.value(kind, field, getattr(annotation, field)))
        sdr = self.value(kind, "color", annotation.color, Mode.SDR)
        annotation.color = sdr
        if mode == Mode.HDR:
            hdr = self.value(kind, "color", mode=Mode.HDR)
            annotation.color = hdr if hdr is not None else default_hdr_colour(sdr, white_nits)
        return annotation

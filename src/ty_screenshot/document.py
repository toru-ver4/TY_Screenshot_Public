"""Non-destructive edit model: mode switches always start from the scRGB original."""
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from .color import Mode, capture_to_edit

Tool = Literal["select", "arrow", "rectangle", "step", "blur", "text", "callout"]


@dataclass
class Annotation:
    kind: Tool
    start: tuple[float, float]
    end: tuple[float, float]
    color: tuple[float, float, float] = (255, 64, 64)
    width: float = 4.0
    text: str = ""
    font_size: int = 24
    number: int = 1
    blur_radius: int = 12
    text_horizontal: str = "left"
    text_vertical: str = "top"

    @property
    def step_radius(self):
        return self.font_size * .8

    @property
    def bounds(self):
        x, y = self.start
        u, v = self.end
        if self.kind == "step":
            r = self.step_radius
            return x - r, y - r, x + r, y + r
        return min(x, u), min(y, v), max(x, u), max(y, v)

    def move(self, dx, dy):
        self.start = self.start[0] + dx, self.start[1] + dy
        self.end = self.end[0] + dx, self.end[1] + dy


@dataclass
class Document:
    original: np.ndarray
    capture_white_nits: float | np.ndarray = 80.0
    mode: Mode = Mode.SDR
    annotations: list[Annotation] = field(default_factory=list)
    border: int = 0
    border_color: tuple[float, float, float] = (0, 0, 0)
    _undo: list = field(default_factory=list, repr=False)
    _redo: list = field(default_factory=list, repr=False)
    revision: int = 0
    saved_revision: int = 0

    def __post_init__(self):
        self.original = np.array(self.original, dtype=np.float32, copy=True)
        if self.original.ndim != 3 or self.original.shape[-1] != 3:
            raise ValueError("RGB画像が必要です。")
        if min(self.original.shape[:2]) < 1 or not np.isfinite(self.original).all():
            raise ValueError("画像が空か、画素値が不正です。")
        self.original.flags.writeable = False
        if isinstance(self.capture_white_nits, np.ndarray):
            self.capture_white_nits = self.capture_white_nits.copy()
            if self.capture_white_nits.shape != self.original.shape[:2]:
                raise ValueError("SDR白レベルのマップと画像サイズが一致しません。")
            self.capture_white_nits.flags.writeable = False

    @property
    def size(self):
        h, w = self.original.shape[:2]
        return w, h

    @property
    def dirty(self):
        return self.revision != self.saved_revision

    def base(self):
        return capture_to_edit(self.original, self.mode, self.capture_white_nits)

    def _state(self):
        return deepcopy((self.annotations, self.border, self.border_color, self.mode))

    def checkpoint(self):
        self._undo.append(self._state())
        self._undo = self._undo[-50:]
        self._redo.clear()
        self.revision += 1

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self._state())
        self.annotations, self.border, self.border_color, self.mode = self._undo.pop()
        self.revision += 1
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self._state())
        self.annotations, self.border, self.border_color, self.mode = self._redo.pop()
        self.revision += 1
        return True

    def change_mode(self, mode):
        mode = Mode(mode)
        if mode != self.mode:
            self.checkpoint()
            self.mode = mode

    def add(self, annotation):
        self.checkpoint()
        self.annotations.append(annotation)


def demo_document():
    """Absolute luminance patches plus a gradient; useful without capturing the desktop."""
    w, h = 960, 540
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[:] = np.linspace(0, 4, w)[None, :, None]
    for i, nits in enumerate((0, 80, 100, 203, 400, 1000)):
        rgb[80:260, 20 + i * 156:160 + i * 156] = nits / 80
    doc = Document(rgb, 203.0, Mode.HDR)
    doc.annotations = [Annotation("text", (24, 310), (930, 360), (180, 180, 180),
                                  text="scRGB / PQ   ·   0 / 80 / 100 / 203 / 400 / 1000 nits", font_size=24)]
    return doc

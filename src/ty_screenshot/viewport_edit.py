"""Viewport-resolution compositing for interactive moves and blur previews."""
import logging
import math
from dataclasses import dataclass

import numpy as np
from PIL import Image
from PySide6.QtCore import QObject, QRunnable, Signal

from .color import Mode, edit_to_display
from .raster import box_blur, stroke_preview_mask


def intersection(a, b):
    region = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return region if region[0] < region[2] and region[1] < region[3] else None


def enclosing(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def sample_channel(channel, size, box, resampling):
    return np.asarray(Image.fromarray(channel).transform(size, Image.Transform.EXTENT, box, resampling))


@dataclass
class ViewportImage:
    left: int
    top: int
    rgb: np.ndarray
    coverage: np.ndarray | None
    linear: np.ndarray

    @classmethod
    def sample(cls, encoded, size, zoom, origin, mode, white, background):
        height, width = encoded.shape[:2]
        left, top = np.maximum(np.floor(origin), 0).astype(int)
        right, bottom = np.minimum(np.ceil(origin + np.array([width, height])*zoom), size).astype(int)
        if right <= left or bottom <= top:
            return None

        x, y = origin
        box = ((left-x)/zoom, (top-y)/zoom, (right-x)/zoom, (bottom-y)/zoom)
        sample_size = right-left, bottom-top
        method = Image.Resampling.NEAREST if zoom >= 1 else Image.Resampling.BILINEAR

        def sample(channel):
            return sample_channel(channel, sample_size, box, method)

        coverage = None
        if encoded.shape[2] == 4:
            # Resample premultiplied colors so transparent pixels leave no dark fringes.
            alpha = encoded[..., 3]
            coverage = sample(alpha)
            rgb = np.stack([sample(encoded[..., c]*alpha) for c in range(3)], axis=-1)
            np.divide(rgb, coverage[..., None], out=rgb, where=coverage[..., None] > 0)
            linear = edit_to_display(rgb, mode, white)
            linear *= coverage[..., None]
            linear += background * (1-coverage[..., None])
        else:
            rgb = np.stack([sample(encoded[..., c]) for c in range(3)], axis=-1)
            linear = edit_to_display(rgb, mode, 80)
        return cls(left, top, rgb, coverage, linear)

    def draw(self, frame, mode, white):
        height, width = self.linear.shape[:2]
        region = frame[self.top:self.top+height, self.left:self.left+width, :3]
        factor = white/80 if mode == Mode.SDR and self.coverage is None else 1
        np.multiply(self.linear, factor, out=region)


@dataclass
class Layer:
    rect: tuple[int, int, int, int]
    mask: np.ndarray | None = None
    color: np.ndarray | None = None
    radius: int = 0


class PreparationSignals(QObject):
    ready = Signal(object, object)


class ViewportPreparation(QRunnable):
    def __init__(self, key, prepare):
        super().__init__()
        self.key = key
        self.prepare = prepare
        self.signals = PreparationSignals()

    def run(self):
        try:
            renderer = self.prepare()
        except Exception:
            logging.exception("Viewport preparation failed")
            renderer = None
        self.signals.ready.emit(self.key, renderer)


class ViewportEdit:
    def __init__(self, document, base, index, size, zoom, origin, white, background,
                 blur_radius=None, committed_frame=None):
        self.size = size
        self.zoom = zoom
        self.origin = origin
        self.mode = document.mode
        self.white = white
        self.background = background
        width, height = size
        self.viewport = (0, 0, width, height)
        self.capture = self.clip((0, 0, *document.size))
        self.lower = np.zeros((height, width, 4), np.float32)
        if document.border:
            w, h = document.size
            b = document.border
            border = self.clip((-b, -b, w+b, h+b))
            if border:
                l, t, r, b = border
                self.lower[t:b, l:r, :3] = np.asarray(document.border_color)/255
                self.lower[t:b, l:r, 3] = 1
        if self.capture:
            l, t, r, b = self.capture
            ox, oy = origin
            box = ((l-ox)/zoom, (t-oy)/zoom, (r-ox)/zoom, (b-oy)/zoom)
            method = Image.Resampling.NEAREST if zoom >= 1 else Image.Resampling.BILINEAR
            for channel in range(3):
                self.lower[t:b, l:r, channel] = sample_channel(base[..., channel], (r-l, b-t), box, method)
            self.lower[t:b, l:r, 3] = 1

        for annotation in document.annotations[:index]:
            for layer in self.layers(annotation):
                self.paint(self.lower, layer)
        self.upper = [layer for annotation in document.annotations[index+1:] for layer in self.layers(annotation)]
        self.blurred = None
        if blur_radius is not None and self.capture:
            l, t, r, b = self.capture
            radius = self.scaled_radius(blur_radius)
            self.blurred = box_blur(self.lower[t:b, l:r, :3], radius, accumulator=np.float32)

        self.static = self.lower.copy() if self.upper else self.lower
        for layer in self.upper:
            self.paint(self.static, layer)
        if committed_frame is None:
            self.frame = np.ones((height, width, 4), np.float16)
            self.display(self.frame, self.static, self.viewport)
        else:
            self.frame = committed_frame
            if index < len(document.annotations):
                annotation = document.annotations[index]
                old = list(self.layers(annotation))
                if annotation.kind == "text":
                    rect = self.clip(annotation.bounds)
                    if rect:
                        old.append(Layer(rect))
                if old:
                    # The committed image is resampled. Clear its filter footprint
                    # as well as the old viewport mask so edges leave no trail.
                    l, t, r, b = self.affected(old)
                    refresh = intersection((l-2, t-2, r+2, b+2), self.viewport)
                    self.display(self.frame, self.static, refresh)

    def scaled_radius(self, radius):
        return max(1, round(radius*self.zoom))

    def clip(self, rect):
        l, t, r, b = rect
        x, y = self.origin
        return intersection(
            (math.floor(x+l*self.zoom), math.floor(y+t*self.zoom),
             math.ceil(x+r*self.zoom), math.ceil(y+b*self.zoom)), self.viewport)

    def layers(self, annotation):
        if annotation.kind == "blur":
            if self.capture:
                rect = self.clip(annotation.bounds)
                rect = intersection(rect, self.capture) if rect else None
                if rect:
                    yield Layer(rect, radius=self.scaled_radius(annotation.blur_radius))
            return

        passes = [(False, np.asarray(annotation.color, np.float32)/255)]
        if annotation.kind == "step" or (annotation.kind == "callout" and annotation.text):
            passes.append((True, np.zeros(3, np.float32)))
        for text_only, color in passes:
            covered = stroke_preview_mask(annotation, self.zoom, self.origin, self.size, text_only=text_only)
            if covered is not None:
                l, t, mask = covered
                if text_only or annotation.kind == "text":
                    ys = np.flatnonzero(mask.any(axis=1))
                    xs = np.flatnonzero(mask.any(axis=0))
                    if not ys.size:
                        continue
                    l, t = l+xs[0], t+ys[0]
                    mask = mask[ys[0]:ys[-1]+1, xs[0]:xs[-1]+1]
                h, w = mask.shape
                yield Layer((l, t, l+w, t+h), mask, color)

    def paint(self, pixels, layer, blurred=None):
        l, t, r, b = layer.rect
        if layer.radius:
            x, y, u, v = self.capture
            if blurred is None:
                n = layer.radius*3
                x, y, u, v = max(x,l-n), max(y,t-n), min(u,r+n), min(v,b+n)
                blurred = box_blur(pixels[y:v, x:u, :3], layer.radius, accumulator=np.float32)
            pixels[t:b, l:r, :3] = blurred[t-y:b-y, l-x:r-x]
            return
        area = pixels[t:b, l:r]
        alpha = layer.mask[..., None]
        area *= 1-alpha
        area[..., :3] += layer.color*alpha
        area[..., 3:] += alpha

    def display(self, frame, pixels, rect):
        l, t, r, b = rect
        region = pixels[t:b, l:r]
        alpha = region[..., 3:]
        rgb = region[..., :3]
        if np.all(alpha == 1):
            frame[t:b, l:r, :3] = edit_to_display(np.ascontiguousarray(rgb), self.mode, self.white)
        else:
            straight = np.zeros_like(rgb)
            np.divide(rgb, alpha, out=straight, where=alpha > 0)
            linear = edit_to_display(straight, self.mode, self.white)
            frame[t:b, l:r, :3] = linear*alpha + self.background*(1-alpha)

    def affected(self, layers):
        changed = layers[0].rect
        for layer in layers[1:]:
            changed = enclosing(changed, layer.rect)
        for layer in self.upper:
            l, t, r, b = layer.rect
            n = layer.radius*3
            if n and intersection(changed, (l-n, t-n, r+n, b+n)):
                changed = enclosing(changed, layer.rect)
        return changed

    def draw(self, annotation):
        frame = self.frame.copy()
        layers = tuple(self.layers(annotation))
        if not layers:
            return frame, self.static
        pixels = self.lower.copy()
        for layer in layers:
            self.paint(pixels, layer, self.blurred)
        for layer in self.upper:
            self.paint(pixels, layer)
        self.display(frame, pixels, self.affected(layers))
        return frame, pixels

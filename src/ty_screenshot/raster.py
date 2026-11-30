"""Antialiased coverage masks, annotation compositing and blur.

Only coverage is 8-bit. RGB data never makes a round trip through QImage/Pillow.
"""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

from .color import Mode, pq_decode_nits, pq_encode_nits
from .document import Annotation, Document


HIGHLIGHT_WHITE_NITS = 100


def box_blur(rgb, radius, *, accumulator=np.float64):
    """Three separable box passes approximate Gaussian blur, in float32."""
    result = np.asarray(rgb, np.float32).copy()
    radius = max(1, int(radius))
    if accumulator is np.float32:
        # Preview passes can group each axis and keep its scan lines contiguous.
        # Export still accumulates in float64, retaining the original pass order.
        for axis in (0, 1):
            lines = np.ascontiguousarray(np.moveaxis(result, axis, -1))
            for _ in range(3):
                lines = _box_pass(lines, radius, -1, accumulator)
            result = np.moveaxis(lines, -1, axis)
        return result
    for _ in range(3):
        for axis in (0, 1):
            result = _box_pass(result, radius, axis, accumulator)
    return result


def _box_pass(rgb, radius, axis, accumulator):
    pad = [(0, 0)] * 3
    pad[axis] = (radius, radius)
    src = np.pad(rgb, pad, mode="edge")
    shape = list(src.shape)
    shape[axis] += 1
    sums = np.empty(shape, dtype=accumulator)
    first = [slice(None)] * 3
    first[axis] = 0
    sums[tuple(first)] = 0
    first[axis] = slice(1, None)
    np.cumsum(src, axis=axis, dtype=accumulator, out=sums[tuple(first)])
    diameter = 2 * radius + 1
    a, b = [slice(None)] * 3, [slice(None)] * 3
    a[axis], b[axis] = slice(diameter, None), slice(None, -diameter)
    return ((sums[tuple(a)] - sums[tuple(b)]) / diameter).astype(np.float32, copy=False)


def _arrowhead(a):
    x, y = a.start
    u, v = a.end
    angle = math.atan2(v-y, u-x)
    length = max(14, a.width * 4)
    return [(u, v), *((u-length*math.cos(angle+d), v-length*math.sin(angle+d))
                      for d in (-.45, .45))]


def _callout_tail(rect):
    x, _, _, y = rect
    return [(x+20, y-2), (x+20, y+20), (x+45, y-2)]


def _paint_bounds(a):
    x0, y0, x1, y1 = a.bounds
    points = _arrowhead(a) if a.kind == "arrow" else (
        _callout_tail(a.bounds) if a.kind == "callout" else ())
    for x, y in points:
        x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    stroke = 0 if a.kind in ("text", "highlighter") else a.width / 2
    return (math.floor(x0-stroke), math.floor(y0-stroke),
            math.ceil(x1+stroke), math.ceil(y1+stroke))


def canvas_bounds(document, extra=None, *, annotations=None):
    """Return the output rectangle in capture coordinates, with exclusive right/bottom."""
    w, h = document.size
    b = document.border
    left, top, right, bottom = -b, -b, w+b, h+b
    for a in (*(document.annotations if annotations is None else annotations), extra):
        if a is None or a.kind == "blur":
            continue
        x0, y0, x1, y1 = _paint_bounds(a)
        left, top, right, bottom = min(left, x0), min(top, y0), max(right, x1), max(bottom, y1)
    return left, top, right, bottom


def _mask(w, h, annotation, offset=(0, 0), text_only=False, scale=1.0):
    if annotation.kind == "highlighter":
        # A filled, axis-aligned rectangle only needs one coverage vector per axis.
        x0, y0, x1, y1 = annotation.bounds
        x, y = np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32)
        ox, oy = offset
        horizontal = np.clip(np.minimum(x+1, x1*scale+ox) - np.maximum(x, x0*scale+ox), 0, 1)
        vertical = np.clip(np.minimum(y+1, y1*scale+oy) - np.maximum(y, y0*scale+oy), 0, 1)
        return vertical[:, None] * horizontal

    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.translate(*offset)
    p.scale(scale, scale)
    a = annotation
    x, y = a.start
    u, v = a.end
    rect = QRectF(QPointF(x, y), QPointF(u, v)).normalized()
    pen = QPen(QColor("white"), a.width, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if text_only or a.kind == "text":
        font = QFont("Yu Gothic UI")
        font.setPixelSize(a.font_size)
        p.setFont(font)
        horizontal = {"left":Qt.AlignmentFlag.AlignLeft, "center":Qt.AlignmentFlag.AlignHCenter,
                      "right":Qt.AlignmentFlag.AlignRight}
        vertical = {"top":Qt.AlignmentFlag.AlignTop, "center":Qt.AlignmentFlag.AlignVCenter,
                    "bottom":Qt.AlignmentFlag.AlignBottom}
        text_flags = int(horizontal[a.text_horizontal] | vertical[a.text_vertical]) | int(Qt.TextFlag.TextWordWrap)
    if text_only:
        p.setPen(QColor("white"))
        if a.kind == "step":
            r = a.step_radius
            p.drawText(QRectF(x-r, y-r, 2*r, 2*r), Qt.AlignmentFlag.AlignCenter, str(a.number))
        elif a.kind == "callout":
            p.drawText(rect.adjusted(10, 8, -10, -8), text_flags, a.text)
    elif a.kind == "arrow":
        p.drawLine(QPointF(x, y), QPointF(u, v))
        p.setBrush(QColor("white"))
        p.drawPolygon(QPolygonF([QPointF(*point) for point in _arrowhead(a)]))
    elif a.kind == "rectangle":
        p.drawRect(rect)
    elif a.kind == "step":
        r = a.step_radius
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(x, y), r, r)
    elif a.kind == "text":
        p.setPen(QColor("white"))
        p.drawText(rect, text_flags, a.text)
    elif a.kind == "callout":
        p.setBrush(QColor("white"))
        p.drawRoundedRect(rect, 10, 10)
        p.drawPolygon(QPolygonF([QPointF(*point) for point in _callout_tail(a.bounds)]))
    p.end()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())
    return pixels[:, :w*4].reshape(h, w, 4)[..., 3].astype(np.float32) / 255


def stroke_coverages(w, h, annotation, offset, scale=1.0):
    """Return total coverage and optional coloured coverage for a single annotation."""
    coverage = _mask(w, h, annotation, offset, scale=scale)
    if annotation.kind == "step" or (annotation.kind == "callout" and annotation.text):
        label = _mask(w, h, annotation, offset, text_only=True, scale=scale)
        # Composite the black label over the shape, then apply the opacity to the whole object.
        coverage *= 1-label
        label += coverage
        coverage *= annotation.opacity
        label *= annotation.opacity
        return label, coverage
    if annotation.opacity != 1:
        coverage *= annotation.opacity
    return coverage, None


def stroke_preview_mask(annotation, zoom, origin, size):
    """Rasterize a stroke at viewport resolution, clipped to visible pixels."""
    x0, y0, x1, y1 = _paint_bounds(annotation)
    ox, oy = origin
    w, h = size
    left, top = max(0, math.floor(ox+x0*zoom)), max(0, math.floor(oy+y0*zoom))
    right, bottom = min(w, math.ceil(ox+x1*zoom)), min(h, math.ceil(oy+y1*zoom))
    if right <= left or bottom <= top:
        return None
    coverage, colour_coverage = stroke_coverages(right-left, bottom-top, annotation,
                                                (ox-left, oy-top), zoom)
    return left, top, coverage, colour_coverage


def composite_stroke(rgb, opacity, color, coverage, colour_coverage=None):
    """Composite a solid stroke over straight RGB in edit space."""
    remaining = opacity * (1-coverage)
    alpha = coverage + remaining
    ink = coverage if colour_coverage is None else colour_coverage
    combined = rgb * remaining[..., None] + color * ink[..., None]
    np.divide(combined, alpha[..., None], out=combined, where=alpha[..., None] > 0)
    return combined, alpha


def stroke_picker_patch(encoded, origin, annotation, bounds, mode):
    """Render a small image-space patch for the pixel picker during a draft stroke."""
    x0, y0, x1, y1 = bounds
    h, w = encoded.shape[:2]
    ox, oy = map(int, origin)
    patch = np.zeros((y1-y0, x1-x0, 4), np.float32)
    l, t, r, b = max(x0, ox), max(y0, oy), min(x1, ox+w), min(y1, oy+h)
    if r > l and b > t:
        area = patch[t-y0:b-y0, l-x0:r-x0]
        source = encoded[t-oy:b-oy, l-ox:r-ox]
        area[..., :source.shape[2]] = source
        if source.shape[2] == 3:
            area[..., 3] = 1
    mask, colour_mask = stroke_coverages(x1-x0, y1-y0, annotation, (-x0, -y0))
    color = np.asarray(annotation.color, np.float32)/255
    if annotation.kind == "highlighter":
        alpha = patch[..., 3:]
        patch[..., :3] *= alpha
        paint_highlight(patch, color, mask, mode)
        np.divide(patch[..., :3], alpha, out=patch[..., :3], where=alpha > 0)
    else:
        patch[..., :3], patch[..., 3] = composite_stroke(
            patch[..., :3], patch[..., 3], color, mask, colour_mask)
    return patch


def paint_stroke(pixels, color, coverage, colour_coverage=None):
    """Composite a stroke in place over RGB or premultiplied RGBA edit pixels."""
    alpha = coverage[..., None]
    ink = alpha if colour_coverage is None else colour_coverage[..., None]
    pixels *= 1-alpha
    pixels[..., :3] += color * ink
    if pixels.shape[-1] == 4:
        pixels[..., 3:] += alpha


def paint_highlight(pixels, color, coverage, mode):
    """Multiply over the backdrop and use the ink color where it is transparent."""
    strength = coverage[..., None]
    if mode == Mode.HDR:
        ink = pq_decode_nits(color)
        pigment = np.clip(ink / HIGHLIGHT_WHITE_NITS, 0, 1)
    else:
        ink = pigment = color
    attenuation = 1 - strength * (1-pigment)
    rgb = pixels[..., :3]
    if pixels.shape[-1] == 3 or np.all(pixels[..., 3] == 1):
        if mode == Mode.HDR:
            np.copyto(rgb, pq_encode_nits(pq_decode_nits(rgb)*attenuation), where=attenuation != 1)
        else:
            rgb *= attenuation
        return

    alpha = pixels[..., 3:]
    revealed = strength * (1-alpha)
    if mode == Mode.HDR:
        straight = np.zeros_like(rgb)
        np.divide(rgb, alpha, out=straight, where=alpha > 0)
        mixed = pq_decode_nits(straight) * (alpha*attenuation) + ink*revealed
        result_alpha = alpha + revealed
        np.divide(mixed, result_alpha, out=mixed, where=result_alpha > 0)
        result = pq_encode_nits(mixed)
        np.copyto(result, color, where=alpha == 0)
        np.copyto(rgb, result*result_alpha, where=strength > 0)
    else:
        rgb *= attenuation
        rgb += ink * revealed
    alpha += revealed


def hit_annotation(annotation, point, tolerance):
    """Pick visible strokes without letting empty arrow/rectangle interiors block drawing."""
    x, y = point
    x0, y0, x1, y1 = annotation.bounds if annotation.kind == "blur" else _paint_bounds(annotation)
    if not (x0-tolerance <= x <= x1+tolerance and y0-tolerance <= y <= y1+tolerance):
        return False
    if annotation.kind in ("text", "blur", "highlighter"):
        return True
    radius = max(1, math.ceil(tolerance))
    coverage = _mask(2*radius+1, 2*radius+1, annotation, (radius-x, radius-y))
    return bool(np.any(coverage > 0))


def render(document: Document, extra: Annotation | None = None, *, base=None):
    """Render RGB for opaque output, or straight RGBA for an expanded canvas."""
    if base is None and not document.border and not document.annotations and extra is None:
        return document.base()
    w, h = document.size
    b = document.border
    left, top, right, bottom = canvas_bounds(document, extra)
    expanded = (left, top, right, bottom) != (-b, -b, w+b, h+b)
    pixels = np.zeros((bottom-top, right-left, 4 if expanded else 3), np.float32)
    rgb = pixels[..., :3]
    if b:
        rgb[-b-top:h+b-top, -b-left:w+b-left] = np.array(document.border_color) / 255
    if expanded:
        pixels[-b-top:h+b-top, -b-left:w+b-left, 3] = 1
    capture = rgb[-top:h-top, -left:w-left]
    capture[:] = document.base() if base is None else base
    for a in (*document.annotations, extra):
        if a is None:
            continue
        if a.kind == "blur":
            x0, y0, x1, y1 = a.bounds
            x0, y0 = max(0, int(x0)), max(0, int(y0))
            x1, y1 = min(w, math.ceil(x1)), min(h, math.ceil(y1))
            if x1 > x0 and y1 > y0:
                # Blur a padded neighborhood, then apply only the requested rectangle.
                r = a.blur_radius * 3
                l, t, u, v = max(0, x0-r), max(0, y0-r), min(w, x1+r), min(h, y1+r)
                blurred = box_blur(capture[t:v, l:u], a.blur_radius)
                capture[y0:y1, x0:x1] = blurred[y0-t:y1-t, x0-l:x1-l]
            continue
        l, t, u, v = _paint_bounds(a)
        if u <= l or v <= t or a.opacity == 0:
            continue
        region = pixels[t-top:v-top, l-left:u-left]
        coverage, colour_coverage = stroke_coverages(u-l, v-t, a, (-l, -t))
        color = np.asarray(a.color, np.float32)/255
        if a.kind == "highlighter":
            paint_highlight(region, color, coverage, document.mode)
        else:
            paint_stroke(region, color, coverage, colour_coverage)
    if expanded:
        # Convert the premultiplied edit-space composite to straight RGB for export.
        alpha = pixels[..., 3:]
        np.divide(rgb, alpha, out=rgb, where=(alpha > 0) & (alpha < 1))
    return pixels

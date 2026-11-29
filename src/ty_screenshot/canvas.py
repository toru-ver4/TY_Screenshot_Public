"""Physical-pixel viewport with an FP16 scRGB swapchain hosted in a Qt widget."""
from copy import copy, deepcopy
from dataclasses import replace
import logging

import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QImage, QPainter
from PySide6.QtWidgets import QWidget, QInputDialog

from .color import Mode, clipped_components, edit_to_display, quantize, pq_decode_nits, REC2020_XYZ, srgb_decode
from .document import Annotation
from .magnifier import magnified_patch, draw_reticle
from .raster import (canvas_bounds, composite_stroke, hit_annotation, render,
                     stroke_picker_patch, stroke_preview_mask)
from .viewport_edit import ViewportEdit, ViewportImage, ViewportPreparation
from .windows.d3d import Presenter
from .windows.monitor import monitor_for_window


WORKSPACE_GRAY = .02518686  # linear sRGB for #2c2c2c


def pixel_readout(encoded, mode):
    rgb = quantize(encoded,10)
    name = "BT.2100 PQ" if mode == Mode.HDR else "sRGB"
    lines = [f"{name}  /  10-bit",f"R {rgb[0]}    G {rgb[1]}    B {rgb[2]}"]
    if mode == Mode.HDR:
        # Decode the same full-range codes shown above, in double precision.
        pq = rgb.astype(np.float64) / 1023
        luminance = float(pq_decode_nits(pq, dtype=np.float64) @ REC2020_XYZ[1])
        lines.append(f"輝度 Y  {luminance:,.3f} nits")
    return lines


class Canvas(QWidget):
    changed = Signal()
    selection_changed = Signal()
    status = Signal(str)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.document = None
        self.presenter = None
        self.tool = "select"
        self.color = (255, 64, 64)
        self.line_width = 4
        self.font_size = 24
        self.text_horizontal = "left"
        self.text_vertical = "top"
        self.pixel_picker = False
        self._viewport = None
        self._committed_frame = None
        self._viewport_edit = None
        self._viewport_generation = 0
        self._viewport_pending = None
        self._viewport_failed = None
        self._viewport_closed = False
        self._hover_preparation = QTimer(self)
        self._hover_preparation.setSingleShot(True)
        self._hover_preparation.setInterval(90)
        self._hover_preparation.timeout.connect(self.prepare_hovered)
        self._base = None
        self.blur_radius = 12
        self.zoom = 1.0  # physical screen pixels per image pixel
        self.fit = True
        self.pan = np.zeros(2)
        self.selected = None
        self.hovered = None
        self.extra = None
        self._rendered = None
        self._drag = None
        self._moving = None
        self._move_preview = None
        self._edit_transform = None
        self._step_resize_direction = 0
        self._panning = None
        self._queued = False
        self._display = None
        self._fatal = False
        self._hdr_clipped = 0
        self.display_timer = QTimer(self)
        self.display_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.display_timer.setInterval(50)
        self.display_timer.timeout.connect(self.check_display)
        self.display_timer.start()

    def paintEngine(self):
        return None

    def set_document(self, document):
        self.document = document
        self._base = None
        self._hdr_clipped = clipped_components(document.original)
        self.selected = None
        self.hovered = None
        self.extra = None
        self._drag = self._moving = self._move_preview = self._edit_transform = self._panning = None
        self._step_resize_direction = 0
        self.fit = True
        self.pan[:] = 0
        self.invalidate()

    def select(self, index):
        if self.selected != index:
            if self._moving is not None:
                self.stop_move()
            self.selected = index
            self.selection_changed.emit()
        self.schedule()

    def hit_test(self, point):
        if self.document is None:
            return None
        tolerance = 6 * self.devicePixelRatioF() / max(self.transform()[0], .01)
        for i in reversed(range(len(self.document.annotations))):
            if hit_annotation(self.document.annotations[i], point, tolerance):
                return i
        return None

    def update_hover(self, point=None):
        hovered = self.hit_test(point) if point is not None else None
        if self.hovered != hovered:
            self.hovered = hovered
            if hovered is None:
                self._hover_preparation.stop()
            else:
                self._hover_preparation.start()
            self.schedule()
        self.setCursor(Qt.CursorShape.SizeHorCursor if point is not None and self.step_handle_hit(point) else
                       Qt.CursorShape.SizeAllCursor if hovered is not None else
                       Qt.CursorShape.ArrowCursor if self.tool == "select" else Qt.CursorShape.CrossCursor)
        return hovered

    def step_handle(self, annotation, zoom, origin):
        center = origin + np.asarray(annotation.start)*zoom
        distance = annotation.step_radius*zoom + (annotation.width/2)*zoom + 11*self.devicePixelRatioF()
        direction = 1 if center[0]+distance+6 < self.physical_size()[0] else -1
        return center + [distance*direction,0], direction

    def step_handle_hit(self, point):
        if self.document is None or self.selected is None:
            return 0
        annotation = self.document.annotations[self.selected]
        if annotation.kind != "step":
            return 0
        zoom,origin = self.transform()
        handle,direction = self.step_handle(annotation,zoom,origin)
        screen_point = origin+point*zoom
        return direction if np.max(np.abs(handle-screen_point)) <= 7*self.devicePixelRatioF() else 0

    def invalidate(self):
        self._rendered = None
        self._viewport = None
        self._committed_frame = None
        self._viewport_edit = None
        self._viewport_generation += 1
        self.schedule()

    def edit_base(self):
        mode = self.document.mode
        if self._base is None or self._base[0] != mode:
            self._base = mode, self.document.base()
        return self._base[1]

    def prepare_hovered(self):
        if (self.isVisible() and self.document and self.hovered is not None
                and self._moving is None and self.extra is None
                and self.hovered < len(self.document.annotations)):
            index = self.hovered
            self.prepare_viewport(index, self.document.annotations[index].blur_radius
                                  if self.document.annotations[index].kind == "blur" else None)

    def prepare_viewport(self, index, radius):
        if self._viewport_closed or self._display is None or self._base is None:
            return None
        size = self.physical_size()
        zoom, origin = self.transform()
        white = self._display[1]
        mode, base = self._base
        if mode != self.document.mode:
            return None
        key = (self._viewport_generation, size, zoom, *origin, white, mode, index, radius)
        if self._viewport_edit is not None and self._viewport_edit[0] == key:
            return self._viewport_edit[1]
        if self._viewport_pending is not None or self._viewport_failed == key:
            return None

        scene = copy(self.document)
        scene.annotations = [replace(annotation) for annotation in self.document.annotations]
        committed = self._committed_frame
        background = WORKSPACE_GRAY * white/80
        frame = None
        if committed is not None and committed[0] == self.frame_key(size, zoom, origin, white):
            frame = committed[1]

        def build_preview():
            return ViewportEdit(scene, base, index, size, zoom, origin, white, background,
                                radius, None if frame is None else frame.copy())

        job = ViewportPreparation(key, build_preview)
        job.signals.ready.connect(self.viewport_prepared, Qt.ConnectionType.QueuedConnection)
        self._viewport_pending = key
        QThreadPool.globalInstance().start(job)
        return None

    @Slot(object, object)
    def viewport_prepared(self, key, renderer):
        self._viewport_pending = None
        if self._viewport_closed:
            return
        if key[0] == self._viewport_generation:
            if renderer is None:
                self._viewport_failed = key
            else:
                self._viewport_edit = key, renderer
        if self._moving is not None or self.extra is not None or self.tool == "blur":
            self.schedule()

    def schedule(self):
        if not self._queued:
            self._queued = True
            QTimer.singleShot(0, self.draw)

    def set_zoom(self, value):
        self.fit = value is None
        if value is not None:
            self.zoom = max(.05, min(16, value))
        self.pan[:] = 0
        self.schedule()

    def physical_size(self):
        ratio = self.devicePixelRatioF()
        return max(1, round(self.width()*ratio)), max(1, round(self.height()*ratio))

    def transform(self):
        """Map capture coordinates to physical viewport pixels."""
        if self._edit_transform is not None:
            return self._edit_transform
        w, h = self.physical_size()
        if not self.document:
            return 1., np.zeros(2)
        left, top, right, bottom = canvas_bounds(self.document)
        iw, ih = right-left, bottom-top
        if self.fit:
            self.zoom = min((w-48)/iw, (h-48)/ih, 1.0)
            self.zoom = max(.01, self.zoom)
        center = np.array([(left+right)/2, (top+bottom)/2])
        origin = np.array([w, h])/2 - center*self.zoom + self.pan
        return self.zoom, origin

    def point(self, event):
        pos = event.position() * self.devicePixelRatioF()
        zoom, origin = self.transform()
        return (np.array([pos.x(), pos.y()]) - origin)/zoom

    def check_display(self):
        if self.isVisible():
            try:
                display = monitor_for_window(int(self.winId()))
                key = (display.handle, display.white_nits, display.hdr)
                if key != self._display:
                    self._display = key
                    self.schedule()
            except Exception:
                logging.exception("Display state query failed")

    def draw(self):
        self._queued = False
        if not self.isVisible() or self._fatal:
            return
        try:
            w, h = self.physical_size()
            if self.presenter is None:
                self.presenter = Presenter(int(self.winId()), w, h)
            if self._display is None:
                display = monitor_for_window(int(self.winId()))
                self._display = display.handle, display.white_nits, display.hdr
            white = self._display[1]
            background = WORKSPACE_GRAY * white/80
            if self.document:
                zoom, capture_origin = self.transform()
                moving = self._move_preview
                draft_blur = self.extra if self.extra and self.extra.kind == "blur" else None
                layered = moving or draft_blur
                renderer = None
                if layered:
                    index = self.selected if moving else len(self.document.annotations)
                    radius = layered.blur_radius if layered.kind == "blur" else None
                    renderer = self.prepare_viewport(index, radius)
                if renderer is not None:
                    rgba, encoded = renderer.draw(layered)
                    frame = rgba[..., :3]
                    annotations = self.document.annotations
                    if moving:
                        annotations = [*annotations[:index], moving, *annotations[index+1:]]
                    bounds = canvas_bounds(self.document, draft_blur, annotations=annotations)
                    iw, ih = bounds[2]-bounds[0], bounds[3]-bounds[1]
                    origin = capture_origin + np.asarray(bounds[:2])*zoom
                else:
                    preview = self.extra if self.extra and self.extra.kind in (
                        "arrow", "rectangle", "text", "callout") else None
                    extra = None if preview or layered else self.extra
                    if self._rendered is None or extra is not None:
                        encoded = render(self.document, extra, base=self.edit_base())
                        if extra is None:
                            self._rendered = encoded
                    else:
                        encoded = self._rendered
                    bounds = canvas_bounds(self.document, extra)
                    origin = capture_origin + np.asarray(bounds[:2])*zoom
                    ih, iw = encoded.shape[:2]
                    size = (w, h)
                    mode = self.document.mode
                    key = (size, zoom, *origin, mode, white if encoded.shape[2] == 4 else None)
                    if extra is None and self._viewport is not None and self._viewport[0] == key:
                        image = self._viewport[1]
                    else:
                        image = ViewportImage.sample(encoded, size, zoom, origin, mode, white, background)
                        if extra is None:
                            self._viewport = key, image

                    key = self.frame_key(size, zoom, capture_origin, white)
                    if extra is None and self._committed_frame is not None and self._committed_frame[0] == key:
                        rgba = self._committed_frame[1]
                    else:
                        rgba = np.ones((h, w, 4), np.float16)
                        rgba[..., :3] = background
                        if image is not None:
                            image.draw(rgba, mode, white)
                        if extra is None:
                            self._committed_frame = key, rgba
                    if extra is None and (preview or layered or self.selected is not None
                                          or self.hovered is not None or self.pixel_picker):
                        rgba = rgba.copy()
                    frame = rgba[..., :3]
                    if preview:
                        self.draw_stroke_preview(frame, preview, zoom, capture_origin, white, image)
                        preview_bounds = canvas_bounds(self.document, preview)
                        iw, ih = preview_bounds[2]-preview_bounds[0], preview_bounds[3]-preview_bounds[1]
                    elif layered:
                        guide = replace(layered, kind="text")
                        self.draw_stroke_preview(frame, guide, zoom, capture_origin, white, image)
                for index in dict.fromkeys((self.selected, self.hovered)):
                    if index is None or index >= len(self.document.annotations):
                        continue
                    a = moving if moving and index == self.selected else self.document.annotations[index]
                    if a.kind == "step" and index == self.selected:
                        handle,_ = self.step_handle(a,zoom,capture_origin)
                        x,y = np.rint(handle).astype(int)
                        radius = round(5*self.devicePixelRatioF())
                        left_h,top_h = max(0,x-radius),max(0,y-radius)
                        right_h,bottom_h = min(w,x+radius+1),min(h,y+radius+1)
                        if left_h < right_h and top_h < bottom_h:
                            frame[top_h:bottom_h,left_h:right_h] = (0.03,white/80,white/80)
                        continue
                    x0, y0, x1, y1 = a.bounds
                    x0, y0 = np.rint(capture_origin + np.array([x0, y0])*zoom).astype(int)
                    x1, y1 = np.rint(capture_origin + np.array([x1, y1])*zoom).astype(int)
                    for x, y in ((x0,y0),(x1,y0),(x0,y1),(x1,y1)):
                        l, t, r, d = max(0,x-4),max(0,y-4),min(w,x+5),min(h,y+5)
                        if l < r and t < d:
                            frame[t:d,l:r] = ((0.03, white/80, white/80) if index == self.selected
                                             else (.6*white/80,)*3)
                self.status.emit(f"{iw} × {ih} px   ·   {zoom*100:.0f}%   ·   {self.document.mode}   ·   "
                                 f"表示先 SDR白 {white:g} nits" + ("" if self._display[2] else "   ·   表示先HDR無効")
                                 + (f"   ·   PQ範囲外 {self._hdr_clipped} 成分をクリップ" if self.document.mode == Mode.HDR and self._hdr_clipped else ""))
                if self.pixel_picker:
                    if renderer is not None:
                        self.draw_pixel_picker(frame, encoded, zoom, origin, white, view_size=(iw,ih))
                    elif preview:
                        self.draw_pixel_picker(frame, encoded, zoom, capture_origin, white,
                                               (preview, bounds, preview_bounds))
                    else:
                        self.draw_pixel_picker(frame,encoded,zoom,origin,white)
                if self.tool == "blur" and self.hovered is None and not self._moving and not self.extra:
                    self.prepare_viewport(len(self.document.annotations), self.blur_radius)
            else:
                key = (w, h, white)
                if self._committed_frame is None or self._committed_frame[0] != key:
                    rgba = np.ones((h, w, 4), np.float16)
                    rgba[..., :3] = background
                    self._committed_frame = key, rgba
                rgba = self._committed_frame[1]
            self.presenter.present_rgba16(rgba)
        except Exception as error:
            logging.exception("HDR presentation failed")
            self._fatal = True
            self.failed.emit(str(error))

    def set_pixel_picker(self,enabled):
        self.pixel_picker = enabled
        self.schedule()

    def frame_key(self, size, zoom, capture_origin, white):
        return size, zoom, *capture_origin, white, self.document.mode

    def draw_stroke_preview(self, frame, annotation, zoom, origin, white, viewport):
        h, w = frame.shape[:2]
        text_guide = annotation.kind == "text"
        shape = replace(annotation, kind="rectangle", width=1.5/zoom) if text_guide else annotation
        clipped = stroke_preview_mask(shape, zoom, origin, (w, h))
        if clipped is None:
            return
        left, top, mask = clipped
        region = frame[top:top+mask.shape[0], left:left+mask.shape[1]]
        if text_guide:
            # The text box outline is a guide and has no pixels in the saved image.
            yy, xx = np.nonzero(mask)
            alpha = mask[yy, xx, None]
            color = np.array([.03, .8, .8], np.float32)*(white/80)
            region[yy, xx] = region[yy, xx]*(1-alpha) + color*alpha
            return

        color = np.asarray(annotation.color, np.float32)/255
        opaque = mask == 1
        # Fully covered pixels all share the same color, even for a large filled callout.
        solid = edit_to_display(color, self.document.mode, white).astype(frame.dtype)
        np.copyto(region, solid, where=opaque[..., None])
        yy, xx = np.nonzero((mask > 0) & ~opaque)
        if not yy.size:
            return
        stroke = mask[yy, xx]
        yy, xx = yy+top, xx+left
        base_rgb = np.zeros((stroke.size, 3), np.float32)
        base_alpha = np.zeros_like(stroke)
        if viewport is not None:
            x, y, rgb, opacity = viewport.left, viewport.top, viewport.rgb, viewport.coverage
            valid = (xx >= x) & (yy >= y) & (xx < x+rgb.shape[1]) & (yy < y+rgb.shape[0])
            py, px = yy[valid]-y, xx[valid]-x
            base_rgb[valid] = rgb[py, px]
            base_alpha[valid] = 1 if opacity is None else opacity[py, px]
        rgb, alpha = composite_stroke(base_rgb, base_alpha, color, stroke)
        displayed = edit_to_display(rgb, self.document.mode, white)
        frame[yy, xx] = displayed*alpha[:, None] + (WORKSPACE_GRAY*white/80)*(1-alpha[:, None])

    def draw_pixel_picker(self,frame,encoded,zoom,origin,white,draft=None,*,view_size=None):
        cursor = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(cursor):
            return
        ratio = self.devicePixelRatioF()
        position = np.array([cursor.x(),cursor.y()])*ratio
        x,y = np.floor((position-origin)/zoom).astype(int)
        if view_size is not None:
            if not (0 <= x < view_size[0] and 0 <= y < view_size[1]):
                return
            sx, sy = np.floor(position).astype(int)
            h,w = encoded.shape[:2]
            if not (0 <= sx < w and 0 <= sy < h):
                return
            l,t,r,b = max(0,sx-5),max(0,sy-5),min(w,sx+6),min(h,sy+6)
            sample = encoded[t:b,l:r].copy()
            alpha = sample[...,3:]
            np.divide(sample[...,:3], alpha, out=sample[...,:3], where=alpha > 0)
            px, py = sx-l, sy-t
        elif draft:
            annotation, base_bounds, bounds = draft
            left, top, right, bottom = bounds
            if not (left <= x < right and top <= y < bottom):
                return
            l,t,r,b = max(left,x-5),max(top,y-5),min(right,x+6),min(bottom,y+6)
            sample = stroke_picker_patch(encoded, base_bounds[:2], annotation, (l,t,r,b))
            if encoded.shape[2] == 3 and bounds == base_bounds:
                sample = sample[..., :3]
            px, py = x-l, y-t
            x,y = x-left,y-top
        else:
            if not (0 <= y < encoded.shape[0] and 0 <= x < encoded.shape[1]):
                return
            sample, px, py = encoded, x, y
        pixel = sample[py,px]
        lines = pixel_readout(pixel[:3],self.document.mode)
        if pixel.size == 4:
            lines.append(f"不透明度 {pixel[3]:.1%}")
        lines.append(f"X {x}    Y {y}")
        font = QFont("Yu Gothic UI")
        font.setPixelSize(round(13*ratio))
        metrics = QFontMetrics(font)
        padding = round(8*ratio)
        h,w = frame.shape[:2]
        scale = max(6,round(10*ratio))
        patch,cell_x,cell_y = magnified_patch(sample,px,py,5,scale)
        displayed = edit_to_display(patch[...,:3],self.document.mode,white)
        if patch.shape[2] == 4:
            alpha = patch[...,3:]
            displayed = displayed*alpha + (WORKSPACE_GRAY*white/80)*(1-alpha)
        patch = displayed
        draw_reticle(patch,cell_x,cell_y,scale,np.array([.02,.8,.65])*white/80)
        patch_h,patch_w = patch.shape[:2]
        height = patch_h+len(lines)*metrics.lineSpacing()+3*padding
        width = max(patch_w,*(metrics.horizontalAdvance(line) for line in lines))+2*padding
        if width > w or height > h:
            return
        px,py = map(round,position)
        gap = round(16*ratio)
        left = px+gap if px+gap+width <= w else px-gap-width
        top = py-gap-height if py-gap-height >= 0 else py+gap
        left,top = int(np.clip(left,0,w-width)),int(np.clip(top,0,h-height))
        image = QImage(width,height,QImage.Format.Format_RGB32)
        image.fill(QColor("#202020"))
        painter = QPainter(image)
        painter.setFont(font)
        painter.setPen(QColor("#f6f6f6"))
        for index,line in enumerate(lines):
            painter.drawText(padding,patch_h+2*padding+metrics.ascent()+index*metrics.lineSpacing(),line)
        painter.end()
        pixels = np.frombuffer(image.constBits(),np.uint8).reshape(height,width,4)
        lut = srgb_decode(np.arange(256,dtype=np.float32)/255)*(white/80)
        frame[top:top+height,left:left+width] = lut[pixels[...,2::-1]]
        patch_left = left+(width-patch_w)//2
        frame[top+padding:top+padding+patch_h,patch_left:patch_left+patch_w] = patch

    def paintEvent(self, event):
        self.schedule()

    def resizeEvent(self, event):
        self.schedule()

    def showEvent(self, event):
        self.schedule()

    def mousePressEvent(self, event):
        if not self.document or self._edit_transform is not None or self._panning is not None:
            return
        self.setFocus()
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = np.array([event.position().x(), event.position().y()])
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self.point(event)
        direction = self.step_handle_hit(point)
        if direction:
            self._edit_transform = self.transform()
            self._step_resize_direction = direction
            self._moving = deepcopy(self.document.annotations[self.selected])
            self._drag = point
            self.prepare_viewport(self.selected, None)
            return
        target = self.update_hover(point)
        if target is not None or self.tool == "select":
            self.select(target)
            if target is not None:
                self._edit_transform = self.transform()
                self._moving = deepcopy(self.document.annotations[target])
                self._drag = point
                self.prepare_viewport(target, self._moving.blur_radius if self._moving.kind == "blur" else None)
            return
        self.select(None)
        w, h = self.document.size
        if self.tool == "blur" and not (0 <= point[0] < w and 0 <= point[1] < h):
            return
        self._drag = point
        if self.tool == "step":
            number = max((a.number for a in self.document.annotations if a.kind == "step"), default=0)+1
            self.document.add(Annotation("step", tuple(point), tuple(point), self.color,
                                         self.line_width, font_size=self.font_size, number=number))
            self._drag = None
            self.invalidate()
            self.select(len(self.document.annotations)-1)
            self.changed.emit()
            return
        self.extra = Annotation(self.tool, tuple(point), tuple(point), self.color,
                                self.line_width, font_size=self.font_size, blur_radius=self.blur_radius,
                                text_horizontal=self.text_horizontal, text_vertical=self.text_vertical)
        self._edit_transform = self.transform()
        if self.tool == "blur":
            self.prepare_viewport(len(self.document.annotations), self.blur_radius)

    def mouseMoveEvent(self, event):
        if self.pixel_picker:
            self.schedule()
        if self._panning is not None:
            pos = np.array([event.position().x(), event.position().y()])
            self.pan += (pos-self._panning)*self.devicePixelRatioF()
            self._panning = pos
            self.fit = False
            self.schedule()
        elif self.extra is not None:
            self.extra.end = tuple(self.point(event))
            self.schedule()
        elif self._moving is not None:
            a = deepcopy(self._moving)
            delta = self.point(event)-self._drag
            if self._step_resize_direction:
                size = a.font_size + self._step_resize_direction*delta[0]/.8
                a.font_size = max(8,min(180,round(size)))
            else:
                a.move(*delta)
            self._move_preview = a
            self.schedule()
        elif self.document is not None:
            self.update_hover(self.point(event))

    def leaveEvent(self, event):
        if self.pixel_picker:
            self.schedule()
        self.update_hover()

    def stop_move(self):
        self._moving = self._move_preview = self._drag = self._edit_transform = None
        self._step_resize_direction = 0

    def prompt_callout(self, annotation):
        dialog = QInputDialog(self)
        dialog.setWindowTitle("文字の挿入")
        dialog.setLabelText("テキスト")
        dialog.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
        dialog.adjustSize()
        zoom, origin = self.transform()
        ratio = self.devicePixelRatioF()
        x0, y0, x1, y1 = annotation.bounds
        start = self.mapToGlobal(QPoint(*np.rint((origin + np.array([x0,y0])*zoom)/ratio).astype(int)))
        end = self.mapToGlobal(QPoint(*np.rint((origin + np.array([x1,y1+20])*zoom)/ratio).astype(int)))
        bubble = QRect(start, end)
        screen = self.screen().availableGeometry().adjusted(16,16,-16,-16)
        positions = (QPoint(x, y) for x in (screen.left(), screen.right()-dialog.width()+1)
                     for y in (screen.top(), screen.bottom()-dialog.height()+1))

        def overlap(position):
            rect = QRect(position, dialog.size())
            covered = rect.intersected(bubble)
            return covered.width()*covered.height(), (rect.center()-bubble.center()).manhattanLength()

        dialog.move(min(positions, key=overlap))
        self.schedule()
        accepted = dialog.exec()
        text = dialog.textValue()
        dialog.deleteLater()
        return text, accepted

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self._panning is not None:
            self.mouseMoveEvent(event)
            self._panning = None
            return
        if event.button() != Qt.MouseButton.LeftButton or self._panning is not None:
            return
        # Mouse-up always supplies the final geometry, even after coalesced moves.
        if self.document and (self.extra is not None or self._moving is not None):
            self.mouseMoveEvent(event)
        self._edit_transform = None
        if self._moving is not None:
            final = self._move_preview
            original = self._moving
            self.stop_move()
            if final is not None and final != original:
                prepared = self._viewport_edit
                self.document.checkpoint()
                self.document.annotations[self.selected] = final
                self.invalidate()
                if prepared is not None and prepared[0][-2] == self.selected:
                    # Only this layer moved. Its prepared surroundings are still valid.
                    key, renderer = prepared
                    self._viewport_edit = (self._viewport_generation, *key[1:]), renderer
                self.changed.emit()
        if self.extra is not None:
            a = self.extra
            if a.kind in ("text", "callout"):
                auto_size = abs(a.end[0]-a.start[0]) < 20 or abs(a.end[1]-a.start[1]) < 20
                if a.kind == "callout":
                    if auto_size:
                        a.end = (a.start[0]+180, a.start[1]+a.font_size*3)
                    text, ok = self.prompt_callout(a)
                else:
                    self.extra = None
                    text, ok = QInputDialog.getMultiLineText(self, "文字の挿入", "テキスト")
                self.extra = None
                if not ok or not text:
                    self._drag = None
                    self.schedule()
                    return
                a.text = text
                if auto_size:
                    a.end = (a.start[0]+max(180, a.font_size*len(text)*.65), a.start[1]+a.font_size*3)
            self.extra = None
            if np.linalg.norm(np.array(a.end)-a.start) >= 2:
                self.document.add(a)
                self.changed.emit()
            self.invalidate()
        self._drag = None
        if self.document:
            self.update_hover(self.point(event))

    def mouseDoubleClickEvent(self, event):
        if self.document is not None and event.button() == Qt.MouseButton.LeftButton:
            target = self.hit_test(self.point(event))
            if target is None:
                return
            self.select(target)
            a = self.document.annotations[target]
            if a.kind in ("text", "callout"):
                self.stop_move()
                text, ok = QInputDialog.getMultiLineText(self, "文字の編集", "テキスト", a.text)
                if ok and text != a.text:
                    self.document.checkpoint()
                    a.text = text
                    self.invalidate()
                    self.changed.emit()

    def wheelEvent(self, event):
        if not self.document or self._edit_transform is not None:
            return
        self.fit = False
        self.zoom = min(16, max(.05, self.zoom * (1.2 if event.angleDelta().y() > 0 else 1/1.2)))
        self.schedule()

    def keyPressEvent(self, event):
        if self._moving is not None:
            if event.key() == Qt.Key.Key_Escape:
                self.stop_move()
                self.schedule()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selected is not None:
            self.document.checkpoint()
            self.document.annotations.pop(self.selected)
            self.select(None)
            self.hovered = None
            self.invalidate()
            self.changed.emit()
        elif event.key() == Qt.Key.Key_Escape:
            self.extra = None
            self._drag = self._edit_transform = None
            self.select(None)
            self.hovered = None
            self.invalidate()
        else:
            super().keyPressEvent(event)

    def shutdown(self):
        self._viewport_closed = True
        self._hover_preparation.stop()
        self._viewport_edit = None
        if self.presenter:
            self.presenter.close()
            self.presenter = None

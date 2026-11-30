"""Frozen desktop selection; click/drag, hover hit testing, magnifier and refinement."""
import ctypes as C
from ctypes import wintypes as W
import os

import numpy as np
from PySide6.QtCore import Qt, QRect, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QWidget

from .color import Mode, srgb_decode
from .document import Document
from .selection_frame import SelectionFrame
from .theme import ACCENT, ACCENT_HOVER, ACCENT_PRESSED
from .windows.d3d import Presenter
from .windows.monitor import user32, visible_windows


def cursor_position():
    point = W.POINT()
    user32.GetCursorPos(C.byref(point))
    return np.array([point.x, point.y], dtype=int)


class SelectionOverlay(QWidget):
    accepted = Signal(object)
    cancelled = Signal()
    failed = Signal(str)
    window_requested = Signal(object)

    def __init__(self, snapshots):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("TY Screenshot · 範囲選択")
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.monitors = [m for m, _ in snapshots]
        self.origin = np.min([m.rect[:2] for m, _ in snapshots], axis=0)
        right, bottom = np.max([m.rect[2:] for m, _ in snapshots], axis=0)
        self.width_px, self.height_px = right-self.origin[0], bottom-self.origin[1]
        self.original = np.zeros((self.height_px, self.width_px, 3), np.float32)
        for monitor, rgb in snapshots:
            x, y = np.array(monitor.rect[:2])-self.origin
            h, w = rgb.shape[:2]
            self.original[y:y+h, x:x+w] = rgb
        self.windows = visible_windows(os.getpid())
        self.presenter = None
        self._frame_cache = None
        self._desktop_patch = None
        self._banner_key = None
        self._banner_rgba = None
        self.selection = None
        self.selection_monitor = None
        self.refining = False
        self.press = None
        self.before = None
        self.handle = None
        self._queued = False
        self._closed = False
        self.busy = False
        self.window_target = None
        self._action_pressed = None
        self.position = cursor_position()-self.origin
        # Qt establishes the HWND; Win32 sets the physical virtual-desktop bounds.
        self.show()
        user32.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
        user32.SetWindowPos(int(self.winId()), -1, int(self.origin[0]), int(self.origin[1]),
                            int(self.width_px), int(self.height_px), 0x0040)
        self.activateWindow()
        self.setFocus()
        self.hover()

    def paintEngine(self):
        return None

    def schedule(self):
        if not self._queued and not self._closed:
            self._queued = True
            QTimer.singleShot(0, self.draw)

    def monitor_at(self, position):
        x, y = position + self.origin
        return next((m for m in self.monitors
                     if m.rect[0] <= x < m.rect[2] and m.rect[1] <= y < m.rect[3]), None)

    def monitor_bounds(self, monitor):
        return np.asarray(monitor.rect) - np.tile(self.origin, 2)

    def hover(self):
        monitor = self.selection_monitor = self.monitor_at(self.position)
        self.window_target = self.selection = None
        if monitor is not None:
            x, y = self.position + self.origin
            target = next(((hwnd, rect) for hwnd, rect in self.windows
                           if rect[0] <= x < rect[2] and rect[1] <= y < rect[3]), None)
            candidate = target[1] if target else monitor.rect
            x0, y0, x1, y1 = candidate
            # A spanning window's displayed pixels come from the selected
            # monitor so their SDR white is the same as the rest of that display.
            if target and not any(m is not monitor and x0 < m.rect[2] and m.rect[0] < x1
                                  and y0 < m.rect[3] and m.rect[1] < y1 for m in self.monitors):
                self.window_target = target
            self.selection = np.asarray(candidate) - np.tile(self.origin, 2)
            self.clamp()
        self.schedule()

    def clamp(self):
        if self.selection is not None:
            left, top, right, bottom = self.monitor_bounds(self.selection_monitor)
            x0,y0,x1,y1 = np.clip(self.selection, (left,top,left,top), (right,bottom,right,bottom))
            x0,x1 = sorted((x0,x1))
            y0,y1 = sorted((y0,y1))
            self.selection = np.array([x0,y0,x1,y1])

    def toolbar_rects(self):
        monitor = self.selection_monitor
        if monitor is None:
            # Keep the toolbar visible even if the initial pointer is in a gap.
            def distance(m):
                rect = self.monitor_bounds(m)
                nearest = np.clip(self.position, rect[:2], rect[2:]-1)
                return np.sum((self.position-nearest)**2)
            monitor = min(self.monitors, key=distance)
        left,top,right,bottom = self.monitor_bounds(monitor)
        compact = self.refining and self.selection is not None
        width = min(680 if compact else 1100, int(right-left)-16)
        height = min(58 if compact else 100, int(bottom-top))
        x = left+(right-left-width)//2
        y = top+24
        if compact:
            x = (self.selection[0]+self.selection[2]-width)/2
            above, below = self.selection[1]-height-12, self.selection[3]+12
            if below+height <= bottom:
                y = below
            elif above >= top:
                y = above
            else:
                y = below if bottom-self.selection[3] >= self.selection[1]-top else above
        banner = QRect(int(np.clip(x,left,right-width)), int(np.clip(y,top,bottom-height)), width, height)
        button_y = banner.top()+(height-36)//2 if compact else banner.top()+52
        scale = min(1, max(0, width-34)/456)
        cancel_width, capture_width, monitor_width = (round(n*scale) for n in (108,116,232))
        cancel = QRect(banner.right()-8-cancel_width, button_y, cancel_width, 36)
        capture = QRect(cancel.left()-8-capture_width, button_y, capture_width, 36)
        full_monitor = QRect(capture.left()-8-monitor_width, button_y, monitor_width, 36)
        return banner, capture, cancel, full_monitor

    def can_accept(self):
        return (self.refining and not self.busy and self.selection is not None and
                self.selection[2] > self.selection[0] and self.selection[3] > self.selection[1])

    def toolbar_action(self, point):
        _, capture, cancel, full_monitor = self.toolbar_rects()
        x,y = map(int, point)
        if cancel.contains(x,y):
            return "cancel"
        if capture.contains(x,y) and self.can_accept():
            return "capture"
        if full_monitor.contains(x,y) and not self.busy:
            return "monitor"
        return None

    def draw(self):
        self._queued = True
        if self._closed:
            self._queued = False
            return
        try:
            # A slow frame must not leave the next frame at an old queued event
            # position. Press/release still use their timestamped coordinates.
            if not self.busy and (self.press is not None or not self.refining):
                latest = cursor_position()-self.origin
                if not np.array_equal(latest,self.position):
                    self.move_pointer(latest)
            if self.presenter is None:
                self.presenter = Presenter(int(self.winId()), int(self.width_px), int(self.height_px))
            if self._frame_cache is None:
                self._frame_cache = SelectionFrame(self.original)
            bounds, capture_rect, cancel_rect, monitor_rect = self.toolbar_rects()
            bx,by = bounds.x(),bounds.y()
            frame = self._frame_cache.compose(self.selection,self.position,self.refining,
                self.handles() if self.refining and self.selection is not None else (),
                magnify=self.refining and self.press is not None and self.handle is not None,
                avoid=(bx,by,bx+bounds.width(),by+bounds.height()) if self.refining else None,
                white=self.monitor_at(self.position).white_nits)
            text = (""
                    if self.refining else "クリックでウィンドウ／画面  ·  ドラッグで範囲選択  ·  Escで中止")
            if self.busy:
                text = "ウィンドウをキャプチャしています…"
            if self.selection is not None:
                x0,y0,x1,y1 = self.selection
                text = f"{text}    {x1-x0} × {y1-y0} px".strip()
            white = self.monitor_at((bx,by)).white_nits
            hovered = self.toolbar_action(self.position)
            key = (text,bounds.width(),bounds.height(),white,hovered,self._action_pressed,
                   self.refining,self.can_accept(),self.busy)
            if key != self._banner_key:
                banner = QImage(bounds.size(), QImage.Format.Format_RGB32)
                banner.fill(QColor("#142029"))
                p = QPainter(banner)
                font = QFont("Yu Gothic UI")
                font.setPixelSize(17)
                p.setFont(font)
                p.setPen(QColor("#E3F5FF"))
                if self.refining:
                    compact_text = "取得中…" if self.busy else text
                    p.drawText(QRect(12,0,max(0,monitor_rect.left()-bx-24),banner.height()),
                               Qt.AlignmentFlag.AlignVCenter, compact_text)
                else:
                    p.drawText(QRect(18,8,banner.width()-36,36), Qt.AlignmentFlag.AlignVCenter, text)
                font.setPixelSize(15)
                p.setFont(font)
                metrics = p.fontMetrics()
                if not self.refining:
                    p.drawText(QRect(18,52,max(0,monitor_rect.left()-bx-36),36), Qt.AlignmentFlag.AlignVCenter,
                               "Enterでも確定  ·  右クリック／Escで中止")
                actions = (("monitor", monitor_rect, "このモニター全体をキャプチャ", not self.busy),
                           ("capture", capture_rect, "キャプチャ", self.can_accept()),
                           ("cancel", cancel_rect, "キャンセル", True))
                primary = "capture" if self.refining else "monitor"
                for name,rect,label,enabled in actions:
                    accent = name == primary and enabled
                    fill = ACCENT if accent else "#34434d"
                    if hovered == name:
                        fill = ACCENT_HOVER if accent else "#4b5e6c"
                        if self._action_pressed == name:
                            fill = ACCENT_PRESSED if accent else "#25343e"
                    local = rect.translated(-bounds.topLeft())
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(fill))
                    p.drawRoundedRect(local,5,5)
                    p.setPen(QColor("#10202a" if accent else "#E3F5FF" if enabled else "#87959c"))
                    font.setPixelSize(15)
                    label_width = metrics.horizontalAdvance(label)
                    if label_width > local.width()-8:
                        font.setPixelSize(max(1, 15*(local.width()-8)//label_width))
                    p.setFont(font)
                    p.drawText(local,Qt.AlignmentFlag.AlignCenter,label)
                p.end()
                pixels = np.frombuffer(banner.constBits(),np.uint8).reshape(banner.height(),banner.bytesPerLine())
                bgr = pixels[:,:banner.width()*4].reshape(banner.height(),banner.width(),4)
                # Decode 256 distinct UI code values, rather than repeating pow()
                # over every toolbar pixel on every mouse move.
                lut = srgb_decode(np.arange(256,dtype=np.float32)/255)*(white/80)
                rgba = np.ones((banner.height(),banner.width(),4),np.float16)
                rgba[...,0]=lut[bgr[...,2]]
                rgba[...,1]=lut[bgr[...,1]]
                rgba[...,2]=lut[bgr[...,0]]
                self._banner_rgba = rgba
                self._banner_key = key
            frame[by:by+bounds.height(),bx:bx+bounds.width()] = self._banner_rgba
            self.presenter.present_rgba16(frame)
        except Exception as error:
            self.abort()
            self.failed.emit(str(error))
        finally:
            self._queued = False

    def handles(self):
        x0,y0,x1,y1 = self.selection
        return [(x0,y0),((x0+x1)//2,y0),(x1,y0),(x1,(y0+y1)//2),
                (x1,y1),((x0+x1)//2,y1),(x0,y1),(x0,(y0+y1)//2)]

    def event_point(self,event):
        # Use the position timestamped with the event. GetCursorPos can already
        # be at mouse-up when Qt processes a fast mouse-down/move sequence.
        p = event.position()
        return np.rint(np.array([p.x(),p.y()])*self.devicePixelRatioF()).astype(int)

    def mousePressEvent(self, event):
        if self.busy:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.abort()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.position = self.event_point(event)
        if self.monitor_at(self.position) is not self.selection_monitor:
            self.refining = False
        elif self.toolbar_rects()[0].contains(*map(int,self.position)):
            self._action_pressed = self.toolbar_action(self.position)
            self.schedule()
            return
        if not self.refining:
            self.restore_desktop()
            self.hover()
        if self.selection_monitor is None:
            return
        self.press = self.position.copy()
        self.before = self.selection.copy() if self.selection is not None else None
        self.handle = None
        if self.refining:
            for index, pos in enumerate(self.handles()):
                if np.linalg.norm(self.position-pos) <= 12:
                    self.handle = index
                    self.schedule()
                    return
            x,y = self.position
            x0,y0,x1,y1 = self.selection
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                self.refining = False
                self.restore_desktop()
                self.hover()

    def mouseMoveEvent(self, event):
        self.move_pointer(self.event_point(event))

    def move_pointer(self, position):
        if self.busy:
            return
        self.position = np.asarray(position,dtype=int)
        if self._action_pressed is not None or (self.press is None and
                self.toolbar_rects()[0].contains(*map(int,self.position))):
            self.setCursor(Qt.CursorShape.PointingHandCursor if self.toolbar_action(self.position)
                           else Qt.CursorShape.ArrowCursor)
            self.schedule()
            return
        self.setCursor(Qt.CursorShape.CrossCursor)
        if self.press is not None:
            delta = self.position-self.press
            if self.refining:
                self.selection = self.before.copy()
                if self.handle is None:
                    x0,y0,x1,y1 = self.selection
                    left,top,right,bottom = self.monitor_bounds(self.selection_monitor)
                    dx = np.clip(delta[0], left-x0, right-x1)
                    dy = np.clip(delta[1], top-y0, bottom-y1)
                    self.selection += [dx,dy,dx,dy]
                else:
                    if self.handle in (0,6,7): self.selection[0] += delta[0]
                    if self.handle in (0,1,2): self.selection[1] += delta[1]
                    if self.handle in (2,3,4): self.selection[2] += delta[0]
                    if self.handle in (4,5,6): self.selection[3] += delta[1]
                self.clamp()
            elif np.linalg.norm(delta) >= 4:
                self.selection = np.concatenate((self.press, self.position))
                self.clamp()
            self.schedule()
        elif not self.refining:
            self.hover()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._action_pressed is not None:
            action, self._action_pressed = self._action_pressed, None
            self.position = self.event_point(event)
            if self.toolbar_action(self.position) == action:
                if action == "monitor":
                    self.accept_monitor()
                elif action == "capture":
                    self.accept()
                else:
                    self.abort()
            self.schedule()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.press is not None:
            was_refining = self.refining
            dragged = np.linalg.norm(self.event_point(event)-self.press) >= 4
            # Apply the final position even if intermediate moves were coalesced.
            self.mouseMoveEvent(event)
            self.refining = True
            self.press = None
            if not was_refining and not dragged and self.window_target:
                self.busy = True
                self.window_requested.emit(self.window_target)
            self.schedule()

    def mouseDoubleClickEvent(self, event):
        if (self.refining and event.button() == Qt.MouseButton.LeftButton and
                not self.toolbar_rects()[0].contains(*map(int,self.event_point(event)))):
            self.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.abort()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.refining:
                self.accept()
            elif self.selection is not None:
                self.refining = True
                self.schedule()
        elif self.refining and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            dx = int(key == Qt.Key.Key_Right)-int(key == Qt.Key.Key_Left)
            dy = int(key == Qt.Key.Key_Down)-int(key == Qt.Key.Key_Up)
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ControlModifier else 1
            dx,dy = dx*step,dy*step
            x0,y0,x1,y1 = self.selection
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.selection[2:] += [dx,dy]
            else:
                left,top,right,bottom = self.monitor_bounds(self.selection_monitor)
                dx = np.clip(dx,left-x0,right-x1)
                dy = np.clip(dy,top-y0,bottom-y1)
                self.selection += [dx,dy,dx,dy]
            self.clamp()
            self.schedule()

    def accept(self):
        if self.selection is None or self.busy:
            return
        self.clamp()
        x0,y0,x1,y1 = self.selection
        if x1 <= x0 or y1 <= y0:
            return
        doc = Document(self.original[y0:y1,x0:x1], self.selection_monitor.white_nits)
        self.dispose()
        self.accepted.emit(doc)

    def accept_monitor(self):
        monitor = self.monitor_at(self.position)
        if self.busy or monitor is None:
            return
        self.restore_desktop()
        self.selection_monitor = monitor
        self.selection = self.monitor_bounds(monitor)
        self.accept()

    def restore_desktop(self):
        if self._desktop_patch is not None:
            (l,t,r,b), pixels = self._desktop_patch
            self.original[t:b,l:r] = pixels
            self._desktop_patch = None
            self._frame_cache = None

    def apply_window_capture(self,rgb,rect):
        if self._closed:
            return
        # Keep captured pixels 1:1. Never resize a window capture to fit a hit rect.
        x,y = np.array(rect[:2])-self.origin
        h,w = rgb.shape[:2]
        x,y = int(x),int(y)
        left,top,right,bottom = self.monitor_bounds(self.selection_monitor)
        l,t,r,b = max(left,x),max(top,y),min(right,x+w),min(bottom,y+h)
        self.restore_desktop()
        if r>l and b>t:
            self._desktop_patch = (l,t,r,b), self.original[t:b,l:r].copy()
            self.original[t:b,l:r] = rgb[t-y:b-y,l-x:r-x]
        self.busy = False
        self._frame_cache = None
        self.schedule()

    def abort(self):
        self.dispose()
        self.cancelled.emit()

    def dispose(self):
        self._closed = True
        self._frame_cache = None
        self._banner_rgba = None
        self.hide()
        if self.presenter:
            self.presenter.close()
            self.presenter = None
        self.close()
        self.deleteLater()

    def paintEvent(self, event):
        self.schedule()

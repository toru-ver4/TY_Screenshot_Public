"""Qt shell. Image pixels are presented by D3D11, independently of Qt's SDR UI."""
import argparse
from copy import copy, deepcopy
import ctypes as C
from ctypes import wintypes as W
import logging
import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QSettings, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox,
    QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
    QListWidgetItem, QPushButton, QSpinBox, QSlider, QSystemTrayIcon, QVBoxLayout, QWidget)

from . import __version__
from .canvas import Canvas
from .color import Mode, clipped_components
from .document import Document, demo_document
from .export import save_image
from .raster import render
from .selection import SelectionOverlay
from .windows.monitor import monitors, user32
from .colour_picker import hex_colour
from .palette import preview_srgb
from . import recent
from .theme import ACCENT
from .tool_settings import ToolSettings

from .editor_ui import STYLE, TOOL_LABELS, build_editor_ui


WINDOW_TITLE = f"TY Screenshot v{__version__}"

def app_icon():
    image = QPixmap(64, 64)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(ACCENT), 5))
    p.setBrush(QColor("#17232c"))
    p.drawRoundedRect(5, 11, 54, 44, 10, 10)
    p.drawEllipse(21, 23, 22, 22)
    p.drawLine(18, 5, 32, 5)
    p.end()
    return QIcon(image)


class Job(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, function, parent):
        super().__init__(parent)
        self.function = function

    def run(self):
        try:
            self.completed.emit(self.function())
        except Exception as error:
            logging.exception("Background operation failed")
            self.failed.emit(str(error))


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.hook = None
        self._hook_callback = None
        self._print_down = False
        user32.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
        user32.UnregisterHotKey.argtypes = [W.HWND, C.c_int]
        self.print_screen = bool(user32.RegisterHotKey(None, 0x5459, 0x4000, 0x2c))
        self.fallback = bool(user32.RegisterHotKey(None, 0x545a, 0x4000|2|4, 0x7a))  # Ctrl+Shift+F11
        if not self.print_screen:
            # Windows' Snipping Tool can reserve PrintScreen. Intercept only that
            # key while this app runs; no Windows setting or registry is changed.
            callback_type = C.WINFUNCTYPE(C.c_ssize_t,C.c_int,W.WPARAM,W.LPARAM)
            user32.SetWindowsHookExW.argtypes = [C.c_int,callback_type,W.HINSTANCE,W.DWORD]
            user32.SetWindowsHookExW.restype = W.HHOOK
            user32.CallNextHookEx.argtypes = [W.HHOOK,C.c_int,W.WPARAM,W.LPARAM]
            user32.CallNextHookEx.restype = C.c_ssize_t
            user32.UnhookWindowsHookEx.argtypes = [W.HHOOK]
            def keyboard(code,message,data):
                if code >= 0 and C.cast(data,C.POINTER(W.DWORD))[0] == 0x2c:
                    if message in (0x100,0x104):
                        if not self._print_down:
                            self._print_down = True
                            QTimer.singleShot(0,self.callback)
                    elif message in (0x101,0x105):
                        self._print_down = False
                    return 1
                return user32.CallNextHookEx(self.hook,code,message,data)
            self._hook_callback = callback_type(keyboard)
            self.hook = user32.SetWindowsHookExW(13,self._hook_callback,None,0)
        self.available = self.print_screen or bool(self.hook)

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = W.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in (0x5459, 0x545a):
                QTimer.singleShot(0, self.callback)
                return True, 0
        return False, 0

    def close(self):
        if self.print_screen: user32.UnregisterHotKey(None, 0x5459)
        if self.fallback: user32.UnregisterHotKey(None, 0x545a)
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None


class Editor(QMainWindow):
    def __init__(self, *, tool_settings=None):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1240, 820)
        self.setMinimumSize(850, 560)
        self.jobs = set()
        self.overlay = None
        self.capturing = False
        self.saving = False
        self.quitting = False
        self._syncing = False
        self._parameter_edit = None
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        self.last_folder = downloads or str(Path.home() / "Downloads")
        self.recent_folder = recent.recent_folder()
        self.recent_path = None
        self.recent_saved_state = None
        self.recent_writing = False
        self.recent_loading = False
        self.recent_next_action = None
        self.recent_scanning = False
        self.recent_rescan = False
        self.recent_session_undo = {}
        self.recent_timer = QTimer(self)
        self.recent_timer.setSingleShot(True)
        self.recent_timer.setInterval(650)
        self.recent_timer.timeout.connect(self.save_recent)
        self.canvas = Canvas(tool_settings=tool_settings)
        self.canvas_status = QLabel()
        self.statusBar().addWidget(self.canvas_status, 1)
        self.canvas.status.connect(self.canvas_status.setText)
        self.canvas.failed.connect(lambda message: self.error("HDR表示を開始できません", message))
        self.canvas.changed.connect(self.changed)
        self.canvas.display_white_changed.connect(self.changed)
        self.canvas.selection_changed.connect(self.changed)
        build_editor_ui(self)
        self.tray = QSystemTrayIcon(app_icon(),self)
        self.tray.setToolTip("TY Screenshot · PrintScreenでキャプチャ")
        menu = QMenu()
        menu.addAction("キャプチャ",self.begin_capture)
        menu.addAction("エディターを表示",self.restore)
        menu.addSeparator()
        menu.addAction("終了",self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason:self.restore() if reason==QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()
        self.hotkeys = Hotkeys(self.begin_capture)
        QApplication.instance().installNativeEventFilter(self.hotkeys)
        if not self.hotkeys.available:
            self.capture_button.setToolTip("新しいキャプチャ（Ctrl+Shift+F11 / Ctrl+N）")
            self.canvas_status.setText("PrintScreenが使用中です。Ctrl+Shift+F11 またはキャプチャボタンを使えます。")
        else:
            self.canvas_status.setText("PrintScreenでキャプチャ  ·  範囲選択後にキャプチャボタンで確定")
        self.changed()

    def spin(self,layout,label,attr,minimum,maximum,value,callback,*,suffix=""):
        group = QWidget()
        group.setObjectName("parameterControl")
        column = QVBoxLayout(group)
        column.setContentsMargins(0,0,0,0)
        column.setSpacing(2)
        row = QHBoxLayout()
        caption = QLabel(label)
        row.addWidget(caption)
        widget = QSpinBox()
        widget.setRange(minimum,maximum)
        widget.setValue(value)
        widget.setSuffix(suffix)
        # Hide arrow subcontrols in the stylesheet. Qt 6.12's NoButtons mode
        # with this style collapses the editable text rectangle to one pixel.
        widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        widget.setFixedWidth(60)
        widget.setAccessibleName(label)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(minimum,maximum)
        slider.setValue(value)
        slider.setMinimumWidth(80)
        slider.setAccessibleName(f"{label}スライダー")
        slider.valueChanged.connect(widget.setValue)
        widget.valueChanged.connect(slider.setValue)
        widget.valueChanged.connect(callback)
        slider.sliderPressed.connect(lambda:self.begin_parameter_edit(attr))
        slider.sliderReleased.connect(self.end_parameter_edit)
        widget.slider = slider
        widget.caption = caption
        row.addWidget(widget)
        column.addLayout(row)
        column.addWidget(slider)
        layout.addWidget(group)
        return widget

    def begin_parameter_edit(self, attr):
        self._parameter_edit = [self.canvas.document,
            None if attr in ("border","border_color") else self.canvas.selected, attr, False]

    def end_parameter_edit(self):
        self._parameter_edit = None

    def parameter_checkpoint(self, doc, attr):
        index = None if attr in ("border","border_color") else self.canvas.selected
        gesture = self._parameter_edit
        if gesture is not None and gesture[0] is doc and gesture[1:3] == [index,attr]:
            if gesture[3]:
                return
            gesture[3] = True
        doc.checkpoint()

    def set_tool(self, tool):
        self.canvas.tool = tool
        had_selection = self.canvas.selected is not None
        self.canvas.select(None)
        self.canvas.update_hover()
        if not had_selection:
            self.changed()

    def changed(self):
        doc = self.canvas.document
        self._syncing = True
        if doc:
            self.border_spin.setValue(doc.border)
            (self.sdr_button if doc.mode == Mode.SDR else self.hdr_button).setChecked(True)
        index = self.canvas.selected
        item = doc.annotations[index] if doc and index is not None and index < len(doc.annotations) else None
        style = item if item else self.canvas.draft_annotation()
        kind = style.kind
        if item:
            self.parameter_target.setText(f"選択中：{TOOL_LABELS.get(kind, kind)}")
        elif kind == "select":
            self.parameter_target.setText("描画ツールまたはオブジェクトを選択")
        else:
            self.parameter_target.setText(f"新規：{TOOL_LABELS.get(kind, kind)}")
        self.annotation_controls.setEnabled(kind != "select")
        self.opacity_spin.parentWidget().setVisible(kind not in ("select", "blur"))
        self.opacity_spin.setValue(round(style.opacity*100))
        self.width_spin.setValue(round(style.width))
        self.font_spin.setValue(style.font_size)
        size_label = "スタンプサイズ" if kind == "step" else "文字"
        self.font_spin.caption.setText(size_label)
        self.font_spin.setAccessibleName(size_label)
        self.font_spin.slider.setAccessibleName(f"{size_label}スライダー")
        self.blur_spin.setValue(style.blur_radius)
        for attr in ("text_horizontal","text_vertical"):
            combo=getattr(self,f"{attr}_combo")
            combo.setCurrentIndex(combo.findData(getattr(style,attr)))
            combo.setEnabled(item is None or item.kind in ("text","callout"))
        color = style.color
        mode = self.canvas.edit_mode
        white = self.canvas.display_white
        self.color_button.setText(f"色  {hex_colour(preview_srgb(color,mode,white))}")
        self.colour_panel.bind_colour(color,mode,white,(id(doc),index,kind))
        border_colour=doc.border_color if doc else (0,0,0)
        self.border_color_button.setText(f"枠の色  {hex_colour(preview_srgb(border_colour,mode,white))}")
        self.border_colour_panel.bind_colour(border_colour,mode,white,(id(doc),"border"))
        self._syncing = False
        self.save_button.setEnabled(bool(doc) and not self.saving)
        self.copy_button.setEnabled(bool(doc))
        self.pixel_picker_button.setEnabled(bool(doc))
        self.properties.setVisible(bool(doc))
        self.undo_button.setEnabled(bool(doc and doc._undo))
        self.redo_button.setEnabled(bool(doc and doc._redo))
        self.setWindowTitle(f"{WINDOW_TITLE}{(' · '+str(doc.mode)) if doc else ''}{' *' if doc and doc.dirty else ''}")
        if doc and self.recent_path and recent.edit_state(doc) != self.recent_saved_state:
            self.recent_timer.start()

    def toggle_mode(self):
        doc = self.canvas.document
        if doc:
            self.set_mode(Mode.HDR if doc.mode == Mode.SDR else Mode.SDR)

    def set_mode(self, mode):
        if self.canvas.document:
            self.canvas.document.change_mode(mode)
            if self.canvas._moving is not None:
                self.canvas.stop_move()
            self.canvas.selected = None
            self.canvas.hovered = None
            self.canvas.invalidate()
            self.changed()

    def update_annotation_setting(self, attr, value):
        if self._syncing:
            return
        canvas = self.canvas
        doc, index = canvas.document, canvas.selected
        item = doc.annotations[index] if doc and index is not None else None
        kind = item.kind if item else canvas.tool
        if kind == "select":
            return
        canvas.tool_settings.remember(kind, attr, value, canvas.edit_mode)
        if item is not None and getattr(item, attr) != value:
            self.parameter_checkpoint(doc, attr)
            setattr(item, attr, value)
            canvas.invalidate()
            self.changed()
        elif attr == "color":
            self.changed()

    def choose_color(self):
        expanded=self.color_button.isChecked()
        if expanded:
            self.border_color_button.setChecked(False)
            self.border_color_button.setArrowType(Qt.ArrowType.RightArrow)
            self.border_colour_panel.hide()
            self.canvas.check_display()
            self.changed()
        self.color_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.colour_panel.setVisible(expanded)

    def annotation_colour_changed(self,codes):
        self.update_annotation_setting("color", tuple(float(channel) for channel in codes))

    def opacity_changed(self, value):
        self.update_annotation_setting("opacity", value/100)

    def width_changed(self, value):
        self.update_annotation_setting("width", value)

    def font_changed(self, value):
        self.update_annotation_setting("font_size", value)

    def horizontal_changed(self,value):
        self.update_annotation_setting("text_horizontal", value)

    def vertical_changed(self,value):
        self.update_annotation_setting("text_vertical", value)

    def blur_changed(self, value):
        self.update_annotation_setting("blur_radius", value)

    def border_changed(self, value):
        if self._syncing: return
        doc = self.canvas.document
        if doc and value != doc.border:
            self.parameter_checkpoint(doc,"border")
            doc.border = value
            self.canvas.invalidate()
            self.changed()

    def choose_border_color(self):
        expanded=self.border_color_button.isChecked()
        if expanded:
            self.color_button.setChecked(False)
            self.color_button.setArrowType(Qt.ArrowType.RightArrow)
            self.colour_panel.hide()
            self.canvas.check_display()
            self.changed()
        self.border_color_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.border_colour_panel.setVisible(expanded)

    def border_colour_changed(self,codes):
        if self._syncing:return
        doc=self.canvas.document
        if doc and tuple(codes)!=doc.border_color:
            self.parameter_checkpoint(doc,"border_color")
            doc.border_color=tuple(codes)
            self.canvas.invalidate()
            self.changed()

    def set_zoom_preset(self, value):
        if self.canvas.document:
            self.zoom_combo.setCurrentText(value)
            self.zoom_changed()

    def zoom_changed(self):
        value = self.zoom_combo.currentText().strip()
        if value.lower() == "fit":
            self.canvas.set_zoom(None)
        else:
            try:
                self.canvas.set_zoom(float(value.rstrip("%"))/100)
            except ValueError:
                self.zoom_combo.setCurrentText("Fit")
                self.canvas.set_zoom(None)

    def undo(self):
        if self.canvas.document and self.canvas.document.undo():
            if self.canvas._moving is not None:
                self.canvas.stop_move()
            self.canvas.selected = None
            self.canvas.hovered = None
            self.canvas.invalidate()
            self.changed()

    def redo(self):
        if self.canvas.document and self.canvas.document.redo():
            if self.canvas._moving is not None:
                self.canvas.stop_move()
            self.canvas.selected = None
            self.canvas.hovered = None
            self.canvas.invalidate()
            self.changed()

    def run_job(self, function, completed, failed=None):
        job = Job(function,self)
        self.jobs.add(job)
        job.completed.connect(completed)
        job.failed.connect(failed or (lambda message:self.error("処理に失敗しました",message)))
        job.finished.connect(lambda:self.jobs.discard(job))
        job.finished.connect(job.deleteLater)
        job.start()

    def confirm_unsaved(self,title,message,action_text):
        dialog = QMessageBox(QMessageBox.Icon.Question,title,message,parent=self)
        proceed = dialog.addButton(action_text,QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton("キャンセル",QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        accepted = dialog.clickedButton() is proceed
        dialog.deleteLater()
        return accepted

    def begin_capture(self):
        if self.quitting or self.capturing or self.saving or self.recent_loading or self.recent_next_action:
            return
        doc = self.canvas.document
        if doc and doc.dirty and self.recent_path is None:
            if not self.confirm_unsaved("新しいキャプチャ",
                    "現在の画像は未保存です。保存せずに新しくキャプチャしますか？",
                    "新しくキャプチャする"):
                return
        if not self.flush_recent(self.start_capture):
            self.start_capture()

    def start_capture(self):
        self.capturing = True
        self.hide()
        QTimer.singleShot(160,self.capture_desktops)

    def capture_desktops(self):
        logging.info("Starting desktop capture")
        def work():
            from winrt.runtime import init_apartment, ApartmentType
            init_apartment(ApartmentType.MULTI_THREADED)
            from .windows.capture import capture
            snapshots = [(m,capture(monitor=m.handle)) for m in monitors()]
            logging.info("Captured %d monitors",len(snapshots))
            return snapshots
        self.run_job(work,self.show_selection,self.capture_failed)

    def show_selection(self, snapshots):
        logging.info("Opening frozen selection overlay")
        try:
            self.overlay = SelectionOverlay(snapshots)
            self.overlay.accepted.connect(self.captured)
            self.overlay.cancelled.connect(self.cancel_capture)
            self.overlay.failed.connect(self.capture_failed)
            self.overlay.window_requested.connect(self.capture_window)
        except Exception as error:
            self.capture_failed(str(error))

    def captured(self, doc):
        self.overlay = None
        self.capturing = False
        doc.mode = Mode.HDR if self.hdr_button.isChecked() else Mode.SDR
        doc.saved_revision = -1
        self.set_document(doc,recent.new_project_path(self.recent_folder))
        self.save_recent()
        self.restore()

    def capture_window(self,target):
        hwnd,rect = target
        overlay = self.overlay
        def work():
            from winrt.runtime import init_apartment, ApartmentType
            init_apartment(ApartmentType.MULTI_THREADED)
            from .windows.capture import capture
            rgb = capture(window=hwnd)
            # WGC may include invisible resize margins; locate without resampling.
            from .windows.monitor import user32
            outer = W.RECT()
            if user32.GetWindowRect(hwnd,C.byref(outer)):
                if (outer.right-outer.left,outer.bottom-outer.top) == (rgb.shape[1],rgb.shape[0]):
                    return rgb,(outer.left,outer.top,outer.right,outer.bottom)
            return rgb,rect
        def finished(result):
            if self.overlay is overlay:
                overlay.apply_window_capture(*result)
        def failed(message):
            if self.overlay is overlay:
                overlay.dispose()
                self.capture_failed(message)
        self.run_job(work,finished,failed)

    def set_document(self, doc, project_path=None, project_saved=False):
        self.recent_timer.stop()
        previous = self.canvas.document
        if self.recent_path and previous:
            self.recent_session_undo[self.recent_path] = (
                recent.edit_state(previous),previous._undo,previous._redo)
        self.recent_path = project_path
        self.recent_saved_state = recent.edit_state(doc) if project_saved else None
        session = self.recent_session_undo.pop(project_path,None)
        if session and session[0] == self.recent_saved_state:
            doc._undo,doc._redo = session[1:]
        self.empty.hide()
        self.canvas.show()
        self.canvas.set_document(doc)
        self.zoom_combo.setCurrentText("Fit")
        self.changed()

    def flush_recent(self, action):
        """Defer a document switch or exit until the latest edit reaches disk."""
        doc = self.canvas.document
        if not self.recent_path or not doc:
            return False
        if not self.recent_writing and recent.edit_state(doc) == self.recent_saved_state:
            if self.recent_path.is_file():
                return False
            self.recent_saved_state = None
        self.recent_next_action = action
        self.save_recent()
        return True

    def save_recent(self):
        if self.quitting or self.recent_writing or not self.recent_path:
            return
        self.recent_timer.stop()
        doc = self.canvas.document
        path = self.recent_path
        state = recent.edit_state(doc)
        if self.recent_saved_state == state and path.is_file():
            action,self.recent_next_action = self.recent_next_action,None
            if action:
                action()
            return
        snapshot = copy(doc)
        snapshot.annotations = deepcopy(doc.annotations)
        reuse_original = self.recent_saved_state is not None
        self.recent_writing = True

        def finished(_):
            self.recent_writing = False
            self.recent_saved_state = state
            if self.recent_next_action:
                self.save_recent()
            elif recent.edit_state(doc) != state:
                self.recent_timer.start()
            if self.recent_toggle.isChecked():
                self.refresh_recent()

        def failed(message):
            self.recent_writing = False
            self.recent_timer.stop()
            action,self.recent_next_action = self.recent_next_action,None
            if action:
                if self.confirm_unsaved("キャプチャ履歴",
                        f"履歴を保存できませんでした。保存せずに進みますか？\n{message}","保存せずに進む"):
                    self.recent_path = None
                    action()
            else:
                self.error("キャプチャ履歴を保存できませんでした",message)

        self.run_job(lambda:recent.write_project(path,snapshot,state,reuse_original=reuse_original),
                     finished,failed)

    def toggle_recent(self, expanded):
        self.recent_panel.setVisible(expanded)
        self.recent_toggle.setText("最近のキャプチャを隠す" if expanded else "最近のキャプチャを表示")
        self.recent_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        if expanded:
            self.refresh_recent()

    def refresh_recent(self):
        if self.quitting:
            return
        if self.recent_scanning:
            self.recent_rescan = True
            return
        self.recent_scanning = True
        def ready(result):
            self.recent_scanning = False
            self.show_recent(result)
            if self.recent_rescan:
                self.recent_rescan = False
                self.refresh_recent()
        def failed(message):
            self.recent_scanning = self.recent_rescan = False
            self.recent_status.setText(f"履歴を一覧できませんでした。{message}")
        self.run_job(lambda:recent.list_projects(self.recent_folder),ready,failed)

    def show_recent(self, result):
        entries,total,skipped = result
        scrollbar = self.recent_list.horizontalScrollBar()
        scroll_position = scrollbar.value()
        self.recent_list.clear()
        for entry in entries:
            thumbnail = QPixmap()
            thumbnail.loadFromData(entry.thumbnail,"PNG")
            label = entry.path.stem[:19]
            item = QListWidgetItem(QIcon(thumbnail),label)
            item.setToolTip(label)
            item.setData(Qt.ItemDataRole.UserRole,str(entry.path))
            self.recent_list.addItem(item)
            if entry.path == self.recent_path:
                self.recent_list.setCurrentItem(item)
        scrollbar.setValue(scroll_position)
        status = f"{len(entries)}件  ·  {total/1_000_000:,.1f} MB" if entries else "最近のキャプチャはありません"
        if total >= recent.CAPACITY_NOTICE:
            status += "  ·  2 GBを超えています。履歴フォルダーを整理できます。"
        if skipped:
            status += f"  ·  読み取れない項目 {skipped}件"
        self.recent_status.setText(status)

    def open_recent_folder(self):
        try:
            self.recent_folder.mkdir(parents=True,exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.recent_folder))):
                raise OSError(str(self.recent_folder))
        except OSError as error:
            self.error("履歴フォルダーを開けませんでした",str(error))

    def open_recent_item(self, item):
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        if (self.quitting or path == self.recent_path or self.capturing or self.saving
                or self.recent_loading or self.recent_next_action):
            return
        doc = self.canvas.document
        if doc and doc.dirty and self.recent_path is None:
            if not self.confirm_unsaved("キャプチャ履歴",
                    "現在の画像は未保存です。履歴の画像を開きますか？","履歴の画像を開く"):
                return
        if not self.flush_recent(lambda:self.load_recent(path)):
            self.load_recent(path)

    def load_recent(self,path):
        self.recent_loading = True
        self.setEnabled(False)
        def loaded(doc):
            self.recent_loading = False
            self.setEnabled(True)
            self.set_document(doc,path,project_saved=True)
        def failed(message):
            self.recent_loading = False
            self.setEnabled(True)
            self.refresh_recent()
            self.error("キャプチャ履歴を開けませんでした",message)
        self.run_job(lambda:recent.read_project(path),loaded,failed)

    def cancel_capture(self):
        self.overlay = None
        self.capturing = False
        self.restore()

    def capture_failed(self, message):
        self.cancel_capture()
        self.error("キャプチャに失敗しました",message)

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.canvas.check_display()
        self.canvas.schedule()

    def save(self):
        doc = self.canvas.document
        if not doc or self.saving or self.recent_loading or self.recent_next_action: return
        name = f"TY_{time.strftime('%Y%m%d_%H%M%S')}_{doc.mode}.png"
        path,selected = QFileDialog.getSaveFileName(self,"画像を保存",str(Path(self.last_folder)/name),
                                                  "PNG 16-bit (*.png);;AVIF 10-bit RGB 可逆 (*.avif)")
        if not path: return
        if not Path(path).suffix:
            path += ".avif" if selected.startswith("AVIF") else ".png"
        self.last_folder = str(Path(path).parent)
        pixels = self.canvas.rendered_edit() if doc is self.canvas.document else render(doc)
        revision,mode = doc.revision,doc.mode
        self.saving = True
        self.changed()
        self.statusBar().showMessage("保存しています…")
        def finished(result):
            self.saving = False
            doc.saved_revision = revision
            self.changed()
            self.statusBar().showMessage(f"保存しました: {path}",10000)
        def failed(message):
            self.saving = False
            self.changed()
            self.statusBar().clearMessage()
            self.error("画像を保存できませんでした",message)
        self.run_job(lambda:save_image(path,pixels,mode),finished,failed)

    def copy_image(self):
        doc=self.canvas.document
        if doc is None:
            return
        try:
            from .clipboard import clipboard_mime
            QApplication.clipboard().setMimeData(clipboard_mime(doc, encoded=self.canvas.rendered_edit()))
            self.statusBar().showMessage("注釈を合成したsRGB画像をコピーしました。",7000)
            self.canvas.animate_copy()
        except Exception as error:
            logging.exception("Clipboard copy failed")
            self.error("画像をコピーできませんでした",str(error))

    def error(self,title,message):
        QMessageBox.critical(self,title,message)

    def quit(self):
        if self.quitting or self.recent_next_action:
            return
        if self.recent_path and not self.saving and not self.capturing and not self.recent_loading:
            if self.flush_recent(self.finish_quit):
                return
        if self.jobs:
            self.statusBar().showMessage("処理が終わってから終了してください。",5000)
            self.restore()
            return
        if self.recent_path is None and self.canvas.document and self.canvas.document.dirty:
            if not self.confirm_unsaved("終了",
                    "現在の画像は未保存です。保存せずに終了しますか？","保存せずに終了"):
                return
        self.finish_quit()

    def finish_quit(self):
        self.quitting = True
        self.recent_timer.stop()
        if any(job.isRunning() for job in self.jobs):
            QTimer.singleShot(50,self.finish_quit)
            return
        self.hotkeys.close()
        self.canvas.shutdown()
        self.colour_panel.shutdown()
        self.border_colour_panel.shutdown()
        self.tray.hide()
        QApplication.instance().quit()

    def closeEvent(self,event):
        if self.quitting:
            event.accept()
        else:
            event.ignore()
            self.hide()


def main():
    parser = argparse.ArgumentParser(description="TY Screenshot")
    parser.add_argument("--demo",action="store_true",help="HDRテストパターンを表示")
    parser.add_argument("--tray",action="store_true",help="エディターを開かずに常駐")
    parser.add_argument("--capture",action="store_true",help="起動してすぐキャプチャ")
    parser.add_argument("--smoke-test",action="store_true",help="表示しPNG/AVIF保存を確認して終了")
    parser.add_argument("--verify-capture",action="store_true",help="合成パッチの表示→WGC→SDR/HDR保存を検証して終了")
    parser.add_argument("--diagnostics-dir",type=Path,help="診断ファイルの出力先")
    parser.add_argument("--startup-probe",type=Path,help="ウィンドウ表示時刻を記録して終了")
    args = parser.parse_args()
    # Before Qt or monitor APIs: preserve physical pixel coordinates at mixed DPI.
    user32.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    packaged = getattr(sys,"frozen",False) or "__compiled__" in globals()
    log_root = args.diagnostics_dir or (Path.home()/"AppData"/"Local"/"TY_Screenshot" if packaged
                                       else Path(__file__).resolve().parents[2]/"artifacts")
    log_root.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(filename=log_root/"app.log",level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",encoding="utf-8")
    application = QApplication(sys.argv[:1])
    application.setApplicationName("TY Screenshot")
    application.setApplicationVersion(__version__)
    application.setQuitOnLastWindowClosed(False)
    application.setStyle("Fusion")
    application.setStyleSheet(STYLE)
    storage = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "TY Screenshot", "TY Screenshot")
    application.aboutToQuit.connect(storage.sync)
    editor = Editor(tool_settings=ToolSettings(storage))
    if args.smoke_test:
        smoke_document = demo_document()
        # Keep the displayed patch below 80 nits. Export the full-range demo separately.
        editor.set_document(Document(smoke_document.original / 16, mode=Mode.HDR))
    elif args.demo:
        editor.set_document(demo_document())
    if not args.tray or args.verify_capture:
        editor.show()
    if not (args.demo or args.smoke_test or args.verify_capture or args.startup_probe):
        QTimer.singleShot(0,editor.refresh_recent)
    if args.verify_capture:
        from .native_diagnostics import schedule_capture_check
        schedule_capture_check(editor,application,log_root)
    if args.capture:
        QTimer.singleShot(100,editor.begin_capture)
    if args.startup_probe:
        def ready():
            if not editor.windowHandle().isExposed():
                QTimer.singleShot(10,ready)
                return
            args.startup_probe.parent.mkdir(parents=True,exist_ok=True)
            args.startup_probe.write_text(json.dumps({"ready_perf_counter":time.perf_counter(),
                "packaged":packaged,"print_screen":editor.hotkeys.available}),encoding="utf-8")
            editor.hotkeys.close()
            editor.canvas.shutdown()
            application.quit()
        QTimer.singleShot(0,ready)
    if args.smoke_test:
        def smoke():
            success = False
            try:
                if editor.canvas._fatal or editor.canvas.presenter is None:
                    raise RuntimeError("FP16表示を開始できませんでした。")
                doc = smoke_document
                pixels = render(doc)
                save_image(log_root/"smoke-hdr.png",pixels,doc.mode)
                save_image(log_root/"smoke-hdr.avif",pixels,doc.mode)
                project = log_root / "smoke.tycapture"
                recent.write_project(project, doc, recent.edit_state(doc), reuse_original=False)
                entries, _, _ = recent.list_projects(log_root)
                entry = next((item for item in entries if item.path == project), None)
                if recent.read_project(project).size != doc.size or entry is None:
                    raise RuntimeError("履歴ファイルを読み直せませんでした。")
                if not QPixmap().loadFromData(entry.thumbnail, "PNG"):
                    raise RuntimeError("履歴のサムネイルを読み直せませんでした。")
                (log_root/"smoke-result.txt").write_text(
                    f"display_ok={not editor.canvas._fatal}\nsize={doc.size}\n",encoding="utf-8")
                success = True
            except Exception:
                logging.exception("Smoke test failed")
            finally:
                editor.hotkeys.close()
                editor.canvas.shutdown()
                application.exit(0 if success else 1)
        QTimer.singleShot(250,smoke)
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())

"""Real editor controls and canvas mouse handlers without native rendering/hotkeys."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QAbstractNativeEventFilter, QPoint, QPointF, Qt, QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMessageBox

from ty_screenshot import app as shell
from ty_screenshot.canvas import Canvas, QInputDialog
from ty_screenshot.document import Annotation, Document


class Mouse:
    def __init__(self, x, y): self.pos = QPointF(x,y)
    def position(self): return self.pos
    def button(self): return Qt.MouseButton.LeftButton


def test_picker_reports_10bit_codes_and_absolute_hdr_y():
    from ty_screenshot.canvas import pixel_readout
    from ty_screenshot.color import Mode
    assert pixel_readout([0,.5,1],Mode.SDR)==["sRGB  /  10-bit","R 0    G 512    B 1023"]
    # Different pre-quantization values that produce the same displayed codes
    # must also produce the same luminance.
    for offset in (-.4, .4):
        gray = np.full(3,(768+offset)/1023)
        assert pixel_readout(gray,Mode.HDR)==[
            "BT.2100 PQ  /  10-bit", "R 768    G 768    B 768", "輝度 Y  990.014 nits"]
    rgb=np.array([768.4,511.6,0])/1023
    assert pixel_readout(rgb,Mode.HDR)[1:]==[
        "R 768    G 512    B 0", "輝度 Y  322.926 nits"]


def test_picker_magnifies_same_hdr_pixel_it_reports_at_canvas_zoom(editor,monkeypatch):
    from ty_screenshot import canvas as module
    from ty_screenshot.color import Mode, edit_to_display

    canvas = editor.canvas
    canvas.document.mode = Mode.HDR
    canvas.resize(620,480)
    monkeypatch.setattr(canvas,"mapFromGlobal",lambda _:QPoint(210,210))
    monkeypatch.setattr(canvas,"devicePixelRatioF",lambda:1)
    sampled = []
    readout = module.pixel_readout

    def record(pixel,mode):
        sampled.append(pixel.copy())
        return readout(pixel,mode)

    monkeypatch.setattr(module,"pixel_readout",record)
    encoded = np.full((20,20,3),.2,np.float32)
    encoded[10,10] = [.7,.42,.14]
    frame = np.zeros((480,620,3),np.float32)
    canvas.draw_pixel_picker(frame,encoded,2,np.array([190.,190.]),80)
    np.testing.assert_array_equal(sampled,[encoded[10,10]])
    expected = edit_to_display(encoded[10,10],Mode.HDR,80)
    rows,cols = np.nonzero(np.all(np.isclose(frame,expected,atol=1e-6),axis=2))
    assert rows.size == 100
    assert np.ptp(rows) == np.ptp(cols) == 9


def test_text_alignment_changes_rendered_text_and_undo(editor):
    from ty_screenshot.raster import render
    doc=editor.canvas.document
    doc.annotations[1].text="I"
    doc.annotations[1].font_size=16
    editor.canvas.select(1)
    before=render(doc)
    editor.text_horizontal_combo.setCurrentIndex(2)
    editor.text_vertical_combo.setCurrentIndex(2)
    after=render(doc)
    y_before,x_before=np.nonzero(np.any(before[150:220,250:450]!=0,axis=2))
    y_after,x_after=np.nonzero(np.any(after[150:220,250:450]!=0,axis=2))
    assert x_after.mean() > x_before.mean()+40
    assert y_after.mean() > y_before.mean()+15
    assert doc.undo() and doc.undo()
    np.testing.assert_array_equal(render(doc),before)


class NoHotkeys(QAbstractNativeEventFilter):
    available = True
    def __init__(self, callback): super().__init__()
    def nativeEventFilter(self, *args): return False, 0
    def close(self): pass


def test_stamp_handle_resizes_in_place_and_is_undoable(editor):
    canvas = editor.canvas
    canvas.resize(640,480)
    editor.set_tool("step")
    canvas.mousePressEvent(Mouse(180,300))
    stamp = canvas.document.annotations[-1]
    assert canvas.selected == 2
    assert editor.font_spin.caption.text() == "スタンプサイズ"
    zoom,origin = canvas.transform()
    handle,_ = canvas.step_handle(stamp,zoom,origin)
    x,y = (handle-origin)/zoom
    canvas.mousePressEvent(Mouse(x,y))
    canvas.mouseReleaseEvent(Mouse(x+16,y))
    enlarged = canvas.document.annotations[-1]
    assert enlarged.start == stamp.start and enlarged.number == stamp.number
    assert enlarged.font_size == stamp.font_size+20
    assert editor.font_spin.value() == enlarged.font_size
    handle,_ = canvas.step_handle(enlarged,zoom,origin)
    x,y = (handle-origin)/zoom
    canvas.mousePressEvent(Mouse(x,y))
    canvas.mouseReleaseEvent(Mouse(x-24,y))
    assert canvas.document.annotations[-1].font_size < stamp.font_size
    assert canvas.document.undo()
    assert canvas.document.annotations[-1] == enlarged
    assert canvas.document.undo()
    assert canvas.document.annotations[-1] == stamp


def test_recent_panel_flushes_and_reopens_latest_edit(editor,tmp_path):
    from PySide6.QtTest import QTest
    from ty_screenshot import recent

    def wait_until(predicate):
        for _ in range(200):
            if predicate():
                return
            QTest.qWait(20)
        pytest.fail("Recent background operation did not complete")

    editor.recent_folder = tmp_path
    doc = Document(np.zeros((60,90,3),np.float32),saved_revision=-1)
    project = recent.new_project_path(tmp_path)
    editor.set_document(doc,project)
    editor.save_recent()
    wait_until(lambda:project.is_file() and not editor.recent_writing)
    assert editor.recent_panel.isHidden()
    assert editor.recent_toggle.objectName() == "recentToggle"
    assert editor.recent_toggle.arrowType() == Qt.ArrowType.RightArrow
    editor.recent_toggle.click()
    assert editor.recent_toggle.arrowType() == Qt.ArrowType.DownArrow
    wait_until(lambda:editor.recent_list.count() == 1 and not editor.jobs)

    doc.add(Annotation("step",(30,30),(30,30),number=2))
    editor.changed()
    editor.flush_recent(lambda:editor.set_document(Document(np.ones((60,90,3),np.float32))))
    wait_until(lambda:editor.canvas.document is not doc and not editor.jobs)
    editor.open_recent_item(editor.recent_list.item(0))
    wait_until(lambda:editor.recent_path == project and not editor.jobs)
    loaded = editor.canvas.document
    assert loaded.annotations == doc.annotations
    assert loaded.undo() and not loaded.annotations
    assert len(list(tmp_path.glob("*.tycapture"))) == 1


@pytest.fixture
def editor(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    qt.setStyle("Fusion")
    qt.setStyleSheet(shell.STYLE)
    monkeypatch.setattr(shell, "Hotkeys", NoHotkeys)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self:None)
    monkeypatch.setattr(Canvas, "schedule", lambda self:None)
    obj = shell.Editor()
    obj.canvas.display_timer.stop()
    obj.canvas.point = lambda event:np.array([event.position().x(),event.position().y()])
    doc = Document(np.zeros((400,500,3),np.float32))
    doc.annotations = [Annotation("arrow",(50,50),(200,50),(20,80,220),7,font_size=36),
                       Annotation("text",(250,150),(450,220),text="Original",font_size=32)]
    obj.canvas.set_document(doc)
    obj.changed()
    yield obj
    qt.removeNativeEventFilter(obj.hotkeys)
    obj.tray.hide()
    obj.deleteLater()


def test_numeric_inputs_have_room_for_text_with_actual_stylesheet(editor):
    editor.show()
    QApplication.processEvents()
    for name in ("width_spin","font_spin","blur_spin","border_spin"):
        control = getattr(editor,name)
        assert control.lineEdit().width() >= 30


@pytest.mark.parametrize("tool",["arrow","rectangle","step","blur","text","callout"])
def test_drawing_tool_can_hover_select_move_and_undo_existing_object(editor,tool):
    canvas = editor.canvas
    editor.set_tool(tool)
    canvas.mouseMoveEvent(Mouse(100,50))
    assert canvas.hovered == 0
    assert canvas.cursor().shape() == Qt.CursorShape.SizeAllCursor
    assert canvas.selected is None
    canvas.mousePressEvent(Mouse(100,50))
    assert canvas.selected == 0 and canvas.extra is None
    assert editor.width_spin.value() == 7
    assert editor.font_spin.value() == 36
    assert editor.color_button.text() == "色  #1450DC"
    canvas.mouseReleaseEvent(Mouse(120,70))
    assert canvas.tool == tool
    assert len(canvas.document.annotations) == 2
    assert canvas.document.annotations[0].start == (70,70)
    assert canvas.document.undo()
    assert canvas.document.annotations[0].start == (50,50)


def test_blank_arrow_bounds_still_allow_new_drawing(editor):
    canvas = editor.canvas
    canvas.document.annotations[0].end = (200,120)
    editor.set_tool("rectangle")
    canvas.mousePressEvent(Mouse(70,100))
    assert canvas.selected is None and canvas.extra.kind == "rectangle"
    canvas.mouseReleaseEvent(Mouse(110,130))
    assert len(canvas.document.annotations) == 3
    assert canvas.document.annotations[-1].kind == "rectangle"


def test_drag_uses_stable_coordinates_and_can_reselect_outside_capture(editor):
    from ty_screenshot.raster import canvas_bounds

    canvas = editor.canvas
    canvas.point = Canvas.point.__get__(canvas)
    canvas.resize(640,480)
    editor.set_tool("rectangle")
    zoom, origin = canvas.transform()

    def mouse(point):
        return Mouse(*((origin + np.asarray(point)*zoom) / canvas.devicePixelRatioF()))

    canvas.mousePressEvent(mouse((-20,-10)))
    canvas.mouseMoveEvent(mouse((20,20)))
    canvas.mouseReleaseEvent(mouse((35,30)))
    rect = canvas.document.annotations[-1]
    np.testing.assert_allclose(rect.start, (-20,-10))
    np.testing.assert_allclose(rect.end, (35,30))
    assert canvas_bounds(canvas.document) == (-22,-12,500,400)

    zoom, origin = canvas.transform()
    canvas.mousePressEvent(mouse((-20,15)))
    assert canvas.selected == 2
    canvas.mouseMoveEvent(mouse((-50,15)))
    np.testing.assert_array_equal(canvas.transform()[1], origin)
    canvas.mouseReleaseEvent(mouse((-60,15)))
    np.testing.assert_allclose(canvas.document.annotations[2].start, (-60,-10))
    assert canvas.document.undo()
    assert canvas.document.annotations[2] == rect


def test_canvas_previews_overflow_over_workspace(editor, monkeypatch):
    from ty_screenshot.canvas import WORKSPACE_GRAY

    canvas = editor.canvas
    canvas.resize(640,480)
    canvas.set_document(Document(np.ones((80,100,3),np.float32)))
    canvas.document.add(Annotation("rectangle",(-40,-30),(20,20), color=(255,0,0),width=4))
    canvas._display = (0,160,True)
    frames = []

    class Presenter:
        def present_rgba16(self, frame):
            frames.append(frame)

    canvas.presenter = Presenter()
    monkeypatch.setattr(canvas,"isVisible",lambda:True)
    canvas.draw()
    assert not canvas._fatal
    zoom, origin = canvas.transform()

    def displayed(point):
        x,y = np.floor(origin + zoom*np.asarray(point)).astype(int)
        return frames[0][y,x,:3]

    np.testing.assert_allclose(displayed((-20,-15)), WORKSPACE_GRAY*2, atol=2e-5)
    np.testing.assert_allclose(displayed((-40,-15)), (2,0,0), atol=1e-6)
    np.testing.assert_allclose(displayed((60,50)), (2,2,2), atol=1e-6)


@pytest.mark.parametrize("kind, end", [
    ("rectangle",(-40,55)), ("arrow",(-40,20)), ("text",(-40,55)), ("callout",(-40,55)),
])
def test_stroke_preview_reuses_background_and_clears_previous_position(editor, monkeypatch, kind, end):
    from ty_screenshot import canvas as module

    canvas = editor.canvas
    canvas.resize(640,480)
    canvas.set_document(Document(np.ones((80,100,3),np.float32)))
    canvas._display = (0,80,True)
    frames = []
    canvas.presenter = type("Presenter", (), {
        "present": lambda self, frame: None,
        "present_rgba16": lambda self, frame: frames.append(frame),
    })()
    monkeypatch.setattr(canvas,"isVisible",lambda:True)
    canvas.draw()
    zoom, origin = canvas._edit_transform = canvas.transform()

    def unexpected_render(*args):
        pytest.fail("Dragging a stroke rendered the entire capture again")

    monkeypatch.setattr(module,"render",unexpected_render)
    frames.clear()
    canvas.extra = Annotation(kind,(15,20),end,color=(255,0,0),width=4)
    canvas.draw()
    canvas.extra.end = (25,35)
    canvas.draw()
    assert not canvas._fatal and len(frames) == 2
    x,y = np.floor(origin + zoom*np.array([-25,20])).astype(int)
    if kind == "text":
        assert frames[0][y,x,1] > module.WORKSPACE_GRAY
    else:
        np.testing.assert_array_equal(frames[0][y,x], (1,0,0,1))
    np.testing.assert_allclose(frames[1][y,x,:3],module.WORKSPACE_GRAY,atol=1e-5)


@pytest.mark.parametrize("confirmed", [False, True])
def test_callout_preview_stays_visible_in_new_text_dialog(editor, monkeypatch, confirmed):
    canvas = editor.canvas
    canvas.resize(640,480)
    canvas.set_document(Document(np.zeros((200,300,3),np.float32)))
    canvas._display = (0,80,True)
    frames = []
    canvas.presenter = type("Presenter", (), {
        "present": lambda self, frame: None,
        "present_rgba16": lambda self, frame: frames.append(frame),
    })()
    monkeypatch.setattr(canvas,"isVisible",lambda:True)
    editor.set_tool("callout")
    canvas.mousePressEvent(Mouse(35,40))

    observed = []

    def respond():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QInputDialog):
            return
        try:
            canvas.draw()
            observed.append((canvas.extra.kind, canvas.extra.bounds, len(frames),
                             len(canvas.document.annotations)))
            if confirmed:
                dialog.setTextValue("吹き出し")
                dialog.accept()
        finally:
            if not confirmed or not observed:
                dialog.reject()

    QTimer.singleShot(0, respond)
    canvas.mouseReleaseEvent(Mouse(35,40))
    assert observed == [("callout", (35,40,215,112), 1, 0)]
    zoom, origin = canvas.transform()
    x,y = np.floor(origin + zoom*np.array([70,70])).astype(int)
    assert frames[0][y,x,0] == 1
    assert canvas.extra is None and not canvas._fatal
    assert len(canvas.document.annotations) == int(confirmed)
    if confirmed:
        assert canvas.document.annotations[0].text == "吹き出し"
        assert canvas.document.undo()


@pytest.mark.parametrize("kind", ["text", "callout", "blur"])
def test_moving_annotation_reuses_preview_until_commit(editor, monkeypatch, kind):
    from ty_screenshot import canvas as module

    canvas = editor.canvas
    doc = Document(np.zeros((200,300,3),np.float32))
    annotation = Annotation(kind,(35,40),(155,120),text="Move")
    doc.annotations = [annotation]
    canvas.set_document(doc)
    canvas._display = (0,80,True)
    canvas.presenter = type("Presenter", (), {
        "present": lambda self, frame: None,
        "present_rgba16": lambda self, frame: None,
    })()
    monkeypatch.setattr(canvas, "isVisible", lambda: True)
    canvas.draw()

    def unexpected_render(*args, **kwargs):
        pytest.fail("Moving an annotation rendered the entire capture again")

    monkeypatch.setattr(module, "render", unexpected_render)
    canvas.mousePressEvent(Mouse(75,75))
    canvas.mouseMoveEvent(Mouse(85,80))
    canvas.draw()
    wait_for_preview(canvas)
    cached = canvas._viewport_edit[1]
    canvas.mouseMoveEvent(Mouse(95,85))
    canvas.draw()
    assert not canvas._fatal and canvas._viewport_edit[1] is cached
    assert doc.annotations[0] == annotation and not doc._undo
    canvas.mouseReleaseEvent(Mouse(100,90))
    assert doc.annotations[0].start == (60,55)
    assert canvas._viewport_edit[1] is cached
    assert doc.undo() and doc.annotations[0] == annotation


def test_new_blur_reuses_filtered_background(editor, monkeypatch):
    from ty_screenshot import viewport_edit

    canvas = editor.canvas
    doc = Document(np.zeros((200,300,3),np.float32))
    canvas.set_document(doc)
    canvas._display = (0,80,True)
    canvas.presenter = type("Presenter", (), {
        "present": lambda self, frame: None,
        "present_rgba16": lambda self, frame: None,
    })()
    monkeypatch.setattr(canvas, "isVisible", lambda: True)
    canvas.draw()
    blur = viewport_edit.box_blur
    calls = []

    def count_blurs(*args, **kwargs):
        calls.append(True)
        return blur(*args, **kwargs)

    monkeypatch.setattr(viewport_edit, "box_blur", count_blurs)
    editor.set_tool("blur")
    canvas.mousePressEvent(Mouse(35,40))
    for endpoint in (Mouse(150,100), Mouse(200,130)):
        canvas.mouseMoveEvent(endpoint)
        canvas.draw()
    wait_for_preview(canvas)
    assert len(calls) == 1 and not canvas._fatal and not doc.annotations
    canvas.keyPressEvent(type("Key", (), {"key": lambda self: Qt.Key.Key_Escape})())
    assert canvas.extra is None and canvas._viewport_edit is None and not doc.annotations


def wait_for_preview(canvas):
    from time import sleep

    for _ in range(100):
        QApplication.processEvents()
        if canvas._viewport_pending is None:
            assert canvas._viewport_edit is not None
            return
        sleep(.01)
    pytest.fail("Viewport preparation did not finish")


def test_drag_draws_position_guide_while_preparation_is_blocked(editor, monkeypatch):
    from threading import Event
    from time import sleep
    from ty_screenshot import canvas as module

    canvas = editor.canvas
    canvas.resize(640,480)
    doc = Document(np.zeros((200,300,3),np.float32), annotations=[
        Annotation("callout", (25,30), (135,105), text="Move"),
    ])
    canvas.set_document(doc)
    canvas._display = (0,80,True)
    frames = []
    canvas.presenter = type("Presenter", (), {
        "present": lambda self, frame: None,
        "present_rgba16": lambda self, frame: frames.append(frame),
    })()
    monkeypatch.setattr(canvas, "isVisible", lambda: True)
    canvas.draw()
    frames.clear()
    started, resume = Event(), Event()
    create = module.ViewportEdit

    def delayed(*args):
        started.set()
        assert resume.wait(2)
        return create(*args)

    monkeypatch.setattr(module, "ViewportEdit", delayed)
    try:
        canvas.mousePressEvent(Mouse(80,65))
        assert started.wait(1)
        canvas.mouseMoveEvent(Mouse(170,105))
        canvas.draw()
        zoom, origin = canvas.transform()
        x,y = np.floor(origin+zoom*np.array([180,70])).astype(int)
        assert canvas._viewport_edit is None
        assert len(frames) == 1 and frames[0][y,x,1] > 0
        # Commit while the job is still running. Its old result must be discarded.
        canvas.mouseReleaseEvent(Mouse(170,105))
        assert doc.annotations[0].start == (115,70)
    finally:
        resume.set()
    for _ in range(100):
        QApplication.processEvents()
        if canvas._viewport_pending is None:
            break
        sleep(.01)
    assert canvas._viewport_pending is None and canvas._viewport_edit is None


def test_double_click_text_edits_with_other_tool_active(editor,monkeypatch):
    canvas = editor.canvas
    editor.set_tool("arrow")
    monkeypatch.setattr(QInputDialog,"getMultiLineText",lambda *args:("Edited",True))
    canvas.mousePressEvent(Mouse(300,180))
    canvas.mouseDoubleClickEvent(Mouse(300,180))
    canvas.mouseReleaseEvent(Mouse(300,180))
    assert canvas.document.annotations[1].text == "Edited"
    assert canvas.tool == "arrow"
    assert canvas.document.undo()
    assert canvas.document.annotations[1].text == "Original"


@pytest.mark.parametrize("name,attr,values",[
    ("width_spin","width",[10,16,25]),
    ("font_spin","font_size",[40,70,120]),
    ("blur_spin","blur_radius",[20,35,50]),
    ("border_spin","border",[2,5,9]),
])
def test_slider_live_updates_numeric_input_and_one_undo(editor,name,attr,values):
    canvas = editor.canvas
    canvas.select(0)
    control = getattr(editor,name)
    slider = control.slider
    before = canvas.document.border if attr == "border" else getattr(canvas.document.annotations[0],attr)
    slider.sliderPressed.emit()
    for value in values:
        slider.setValue(value)
        assert control.value() == value
        target = canvas.document if attr == "border" else canvas.document.annotations[0]
        assert getattr(target,attr) == value
    slider.sliderReleased.emit()
    assert len(canvas.document._undo) == 1
    editor.undo()
    target = canvas.document if attr == "border" else canvas.document.annotations[0]
    assert getattr(target,attr) == before
    control.setValue(values[0])
    assert slider.value() == values[0]


@pytest.mark.parametrize("operation,action",[
    ("begin_capture","新しくキャプチャする"),("quit","保存せずに終了")])
@pytest.mark.parametrize("choice",["cancel","close","proceed"])
def test_unsaved_confirmation_uses_clear_actions_and_safe_cancellation(editor,monkeypatch,operation,action,choice):
    editor.canvas.document.checkpoint()
    calls=[]
    monkeypatch.setattr(QApplication.instance(),"quit",lambda:calls.append("quit"))
    timer=QTimer.singleShot
    monkeypatch.setattr(QTimer,"singleShot",lambda ms,callback:
        calls.append("capture") if ms==160 else timer(ms,callback))
    observed=[]
    def respond():
        dialog=QApplication.activeModalWidget()
        assert isinstance(dialog,QMessageBox)
        assert {button.text() for button in dialog.buttons()}=={action,"キャンセル"}
        assert "保存せずに" in dialog.text()
        assert dialog.defaultButton().text()=="キャンセル"
        assert dialog.escapeButton().text()=="キャンセル"
        observed.append(True)
        if choice=="close":dialog.close()
        else:next(b for b in dialog.buttons() if b.text()==(action if choice=="proceed" else "キャンセル")).click()
    timer(0,respond)
    getattr(editor,operation)()
    assert observed
    assert calls==(["capture" if operation=="begin_capture" else "quit"] if choice=="proceed" else [])
    assert getattr(editor,"capturing" if operation=="begin_capture" else "quitting")== (choice=="proceed")


def test_colour_controls_expand_inline_and_apply_to_annotation_or_border(editor):
    canvas=editor.canvas
    canvas.select(0)
    assert editor.colour_panel.isHidden() and editor.border_colour_panel.isHidden()
    editor.color_button.click()
    assert not editor.colour_panel.isHidden()
    assert QApplication.activeModalWidget() is None
    assert not canvas.document._undo  # Merely opening does not change the image.
    editor.colour_panel.palette_buttons[2].click()
    np.testing.assert_allclose(canvas.document.annotations[0].color,[232,8,8],atol=1e-8)
    assert len(canvas.document._undo)==1
    editor.border_color_button.click()
    assert editor.colour_panel.isHidden() and not editor.border_colour_panel.isHidden()
    assert not editor.color_button.isChecked()
    editor.border_colour_panel.palette_buttons[7].click()
    np.testing.assert_allclose(canvas.document.border_color,[251,223,27],atol=1e-8)
    np.testing.assert_allclose(canvas.document.annotations[0].color,[232,8,8],atol=1e-8)
    editor.border_color_button.click()
    assert editor.border_colour_panel.isHidden()
    assert QApplication.activeModalWidget() is None


@pytest.mark.parametrize("border",[False,True])
def test_inline_colour_drag_preserves_anchor_and_groups_undo(editor,border):
    canvas=editor.canvas
    canvas.select(0)
    button=editor.border_color_button if border else editor.color_button
    panel=editor.border_colour_panel if border else editor.colour_panel
    button.click()
    original=canvas.document.border_color if border else canvas.document.annotations[0].color
    anchor=panel.model.anchor.copy()
    panel.brightness_slider.sliderPressed.emit()
    for value in (1000,3000,6000):
        panel.brightness_slider.setValue(value)
        np.testing.assert_array_equal(panel.model.anchor,anchor)
        actual=canvas.document.border_color if border else canvas.document.annotations[0].color
        assert actual==panel.selected_colour
    panel.brightness_slider.sliderReleased.emit()
    assert len(canvas.document._undo)==1
    editor.undo()
    actual=canvas.document.border_color if border else canvas.document.annotations[0].color
    assert actual==original

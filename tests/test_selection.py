"""Regressions for real mouse-event geometry, without desktop capture or D3D."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from types import SimpleNamespace
import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QWidget
from ty_screenshot.selection import SelectionOverlay


class FakeEvent:
    def __init__(self,x,y): self.pos=QPointF(x,y)
    def position(self): return self.pos
    def button(self): return Qt.MouseButton.LeftButton


@pytest.fixture
def overlay(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(SelectionOverlay,"show",lambda self:None)
    monkeypatch.setattr(SelectionOverlay,"schedule",lambda self:None)
    # Build only the event-handling state, not a native capture/presentation HWND.
    obj = SelectionOverlay.__new__(SelectionOverlay)
    QWidget.__init__(obj)
    obj.position = np.array([0,0])
    obj.origin = np.array([0,0])
    obj.width_px,obj.height_px=1000,800
    obj.windows=[]
    obj.monitors=[SimpleNamespace(rect=(0,0,1000,800),white_nits=80.)]
    obj.selection_monitor=obj.monitors[0]
    obj.busy=False
    obj._closed=False
    obj.window_target=None
    obj._desktop_patch=None
    obj.refining=False
    obj.selection=None
    obj.press=None
    obj.handle=None
    obj._action_pressed=None
    obj.devicePixelRatioF=lambda:1.25
    yield obj
    obj.deleteLater()


def test_fast_drag_uses_event_coordinates_and_final_mouse_up(overlay):
    overlay.mousePressEvent(FakeEvent(40,120))
    # Intentionally no mouseMove: OS/Qt can coalesce all intermediate events.
    overlay.mouseReleaseEvent(FakeEvent(240,240))
    np.testing.assert_array_equal(overlay.selection,[50,150,300,300])
    assert overlay.refining


def test_refinement_moves_frozen_selection_with_final_mouse_up(overlay):
    overlay.selection=np.array([50,100,300,250])
    overlay.refining=True
    overlay.mousePressEvent(FakeEvent(100,120))
    overlay.mouseReleaseEvent(FakeEvent(140,160))
    np.testing.assert_array_equal(overlay.selection,[100,150,350,300])


def test_click_requests_actual_window_capture_and_waits(overlay):
    overlay.windows=[(12345,(50,100,350,300))]
    requested=[]
    overlay.window_requested.connect(requested.append)
    overlay.mousePressEvent(FakeEvent(100,120))
    overlay.mouseReleaseEvent(FakeEvent(100,120))
    assert requested==[(12345,(50,100,350,300))]
    assert overlay.busy
    assert overlay.refining
    overlay.original=np.zeros((800,1000,3),np.float32)
    pixels=np.full((200,300,3),12.5,np.float32)
    pixels[20,30]=[20.75,-1.55,-.23]
    overlay._frame_cache=object()
    overlay.apply_window_capture(pixels,(50,100,350,300))
    assert overlay._frame_cache is None
    assert not overlay.busy
    np.testing.assert_array_equal(overlay.original[100:300,50:350],pixels)
    assert np.all(overlay.original[:100]==0)


def toolbar_click(overlay, rect):
    center=rect.center()
    event=FakeEvent(center.x()/1.25,center.y()/1.25)
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)


@pytest.mark.parametrize("bounds,side",[
    ([40,130,190,250],"below"),([850,690,1000,800],"above"),([0,0,1000,800],"inside"),
])
def test_refinement_toolbar_follows_selection_inside_monitor(overlay,bounds,side):
    overlay.selection=np.array(bounds)
    overlay.refining=True
    bar,capture,cancel,monitor=overlay.toolbar_rects()
    assert bar.width() <= 680
    assert bar.left() >= 0 and bar.right() < overlay.width_px
    assert bar.top() >= 0 and bar.bottom() < overlay.height_px
    assert bar.contains(capture) and bar.contains(cancel) and bar.contains(monitor)
    if side=="below":
        assert bar.top() > bounds[3]
    elif side=="above":
        assert bar.bottom() < bounds[1]


def test_mouse_capture_button_preserves_original_hdr_pixels(overlay,monkeypatch):
    overlay.selection=np.array([50,200,300,350])
    overlay.refining=True
    overlay.original=np.full((800,1000,3),12.5,np.float32)
    overlay.original[210,80]=[20.75,-1.55,-.23]
    monkeypatch.setattr(overlay,"dispose",lambda:None)
    accepted=[]
    overlay.accepted.connect(accepted.append)
    toolbar_click(overlay,overlay.toolbar_rects()[1])
    assert len(accepted)==1
    np.testing.assert_array_equal(accepted[0].original,overlay.original[200:350,50:300])
    assert overlay.press is None


def test_toolbar_cancel_and_disabled_capture_do_not_change_selection(overlay,monkeypatch):
    overlay.selection=np.array([50,200,300,350])
    before=overlay.selection.copy()
    accepted=[]; cancelled=[]
    overlay.accepted.connect(accepted.append)
    monkeypatch.setattr(overlay,"abort",lambda:cancelled.append(True))
    toolbar_click(overlay,overlay.toolbar_rects()[1])
    assert not accepted and not overlay.refining
    np.testing.assert_array_equal(overlay.selection,before)
    toolbar_click(overlay,overlay.toolbar_rects()[2])
    assert cancelled==[True]


def test_toolbar_press_dragged_away_does_not_confirm(overlay,monkeypatch):
    overlay.refining=True
    overlay.selection=np.array([50,200,300,350])
    accepted=[]
    monkeypatch.setattr(overlay,"accept",lambda:accepted.append(True))
    center=overlay.toolbar_rects()[1].center()
    overlay.mousePressEvent(FakeEvent(center.x()/1.25,center.y()/1.25))
    overlay.mouseReleaseEvent(FakeEvent(20,300))
    assert not accepted
    np.testing.assert_array_equal(overlay.selection,[50,200,300,350])


def test_toolbar_stays_on_monitor_in_disconnected_desktop(overlay):
    overlay.monitors=[SimpleNamespace(rect=(-1200,200,-200,1000),white_nits=240.),
                      SimpleNamespace(rect=(0,0,1000,800),white_nits=80.)]
    overlay.origin=np.array([-1200,0])
    overlay.width_px=2200
    overlay.position=np.array([300,400])
    overlay.hover()
    banner,capture,cancel,monitor=overlay.toolbar_rects()
    assert banner.left()>=0 and banner.right()<1000
    assert banner.top()>=200 and banner.bottom()<1000
    assert banner.contains(capture) and banner.contains(cancel) and banner.contains(monitor)


def test_desktop_click_keeps_all_3840_columns_and_frozen_hdr_pixels(overlay,monkeypatch):
    overlay.width_px,overlay.height_px = 3840,2160
    overlay.monitors = [SimpleNamespace(rect=(0,0,3840,2160),white_nits=80.)]
    pixel = np.array([12.5,-.125,.5],np.float32)
    overlay.original = np.broadcast_to(pixel,(2160,3840,3))
    requested=[]; accepted=[]
    overlay.window_requested.connect(requested.append)
    overlay.accepted.connect(accepted.append)
    monkeypatch.setattr(overlay,"dispose",lambda:None)
    event = FakeEvent(2800/1.25,1800/1.25)
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)
    np.testing.assert_array_equal(overlay.selection,[0,0,3840,2160])
    assert overlay.refining and not overlay.busy and not requested
    toolbar_click(overlay,overlay.toolbar_rects()[1])
    assert len(accepted)==1 and accepted[0].size==(3840,2160)
    np.testing.assert_array_equal(accepted[0].original[0,0],pixel)
    np.testing.assert_array_equal(accepted[0].original[-1,-1],pixel)


def test_draw_uses_latest_pointer_but_release_keeps_its_timestamp(overlay,monkeypatch):
    import ty_screenshot.selection as module
    overlay.original=np.full((800,1000,3),.5,np.float32)
    overlay._frame_cache=None;overlay._banner_key=None;overlay._banner_rgba=None
    presented=[]
    overlay.presenter=SimpleNamespace(present_rgba16=lambda frame:presented.append(frame))
    overlay.press=np.array([50,150])
    overlay.position=np.array([100,200])
    overlay.selection=np.array([50,150,100,200])
    monkeypatch.setattr(module,"cursor_position",lambda:np.array([300,500]))
    overlay.draw()
    np.testing.assert_array_equal(overlay.position,[300,500])
    np.testing.assert_array_equal(overlay.selection,[50,150,300,500])
    assert presented and presented[0].dtype==np.float16
    overlay.mouseReleaseEvent(FakeEvent(275/1.25,450/1.25))
    overlay.draw()
    np.testing.assert_array_equal(overlay.selection,[50,150,275,450])


@pytest.fixture
def dual_monitor(overlay,monkeypatch):
    overlay.origin = np.array([-1000,0])
    overlay.width_px = 2000
    overlay.monitors = [SimpleNamespace(rect=(-1000,0,0,800),white_nits=240.),
                        SimpleNamespace(rect=(0,0,1000,800),white_nits=80.)]
    overlay.original = np.ones((800,2000,3),np.float32)
    overlay.original[:,:1000] = 3
    overlay.devicePixelRatioF = lambda:1
    monkeypatch.setattr(overlay,"dispose",lambda:None)
    return overlay


@pytest.mark.parametrize("pointer,expected,white", [
    (900,[850,250,1000,450],240.), (1100,[1000,250,1150,450],80.),
])
def test_spanning_window_uses_clicked_monitor_pixels(dual_monitor,pointer,expected,white):
    overlay = dual_monitor
    overlay.windows = [(123,(-150,250,150,450))]
    requested,accepted = [],[]
    overlay.window_requested.connect(requested.append)
    overlay.accepted.connect(accepted.append)
    event = FakeEvent(pointer,350)
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)
    np.testing.assert_array_equal(overlay.selection,expected)
    assert not requested and not overlay.busy
    overlay.accept()
    assert accepted[0].capture_white_nits == white
    np.testing.assert_array_equal(accepted[0].original,white/80)
    np.testing.assert_allclose(accepted[0].base(),1,atol=1e-7)


@pytest.mark.parametrize("start,end,side", [(900,1150,0),(1100,850,1)])
def test_rectangle_drag_and_refinement_stay_on_start_monitor(dual_monitor,start,end,side):
    overlay = dual_monitor
    overlay.mousePressEvent(FakeEvent(start,300))
    overlay.mouseReleaseEvent(FakeEvent(end,400))
    expected = [min(start,1000),300,max(start,1000),400]
    np.testing.assert_array_equal(overlay.selection,expected)
    assert overlay.selection_monitor is overlay.monitors[side]
    assert (overlay.toolbar_rects()[0].left() >= 1000) == bool(side)

    overlay.mousePressEvent(FakeEvent((start+1000)//2,350))
    overlay.mouseReleaseEvent(FakeEvent(end,350))
    np.testing.assert_array_equal(overlay.selection,expected)

    # The handle at the inner edge of a right-hand monitor is on that
    # monitor. On the left-hand monitor, grab just inside the edge.
    overlay.mousePressEvent(FakeEvent(1000 if side else 999,350))
    overlay.mouseReleaseEvent(FakeEvent(end,350))
    np.testing.assert_array_equal(overlay.selection,expected)


@pytest.mark.parametrize("side,white", [(0,240.), (1,80.)])
def test_full_monitor_button_works_over_maximized_window(dual_monitor,side,white):
    overlay = dual_monitor
    monitor = overlay.monitors[side]
    overlay.windows = [(123,monitor.rect)]
    overlay.position = np.array([500+side*1000,350])
    overlay.hover()
    assert overlay.window_target == (123,monitor.rect)
    accepted,requested = [],[]
    overlay.accepted.connect(accepted.append)
    overlay.window_requested.connect(requested.append)
    button = overlay.toolbar_rects()[3].center()
    event = FakeEvent(button.x(),button.y())
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)
    assert not requested
    assert len(accepted) == 1 and accepted[0].size == (1000,800)
    assert accepted[0].capture_white_nits == white
    np.testing.assert_array_equal(accepted[0].original,white/80)


def test_full_monitor_button_recovers_frozen_desktop_after_window_preview(dual_monitor):
    overlay = dual_monitor
    overlay.windows = [(123,(-800,250,-400,450))]
    event = FakeEvent(400,350)
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)
    assert overlay.busy and overlay.refining
    overlay.apply_window_capture(np.full((200,400,3),55,np.float32), overlay.windows[0][1])
    assert overlay.original[300,300,0] == 55
    accepted = []
    overlay.accepted.connect(accepted.append)
    button = overlay.toolbar_rects()[3].center()
    event = FakeEvent(button.x(),button.y())
    overlay.mousePressEvent(event)
    overlay.mouseReleaseEvent(event)
    assert len(accepted) == 1 and accepted[0].size == (1000,800)
    assert accepted[0].capture_white_nits == 240.
    np.testing.assert_array_equal(accepted[0].original,3)

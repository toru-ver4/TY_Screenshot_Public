"""End-to-end Windows color check: FP16 swapchain -> WGC FP16 -> PNG/AVIF.

Captures only this tool's synthetic test window; writes metrics, no desktop images.
Run outside the restricted app sandbox so Windows permits GraphicsCapture.
"""
import ctypes as C
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from ty_screenshot.windows.d3d import Presenter
from ty_screenshot.windows.capture import capture
from ty_screenshot.windows.monitor import monitors, user32
from ty_screenshot.color import TO_709, capture_to_edit, Mode
from ty_screenshot.export import save_image


class PatchWindow(QWidget):
    def __init__(self):
        super().__init__(None,Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("TY Screenshot · 色精度検証")
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.resize(800,240)
        self.presenter = None
    def paintEngine(self): return None
    def paintEvent(self,event): pass


def main():
    user32.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    app = QApplication([])
    window = PatchWindow()
    window.show()
    result = {"ok":False}
    root = Path(__file__).resolve().parents[1]/"artifacts"
    root.mkdir(exist_ok=True)
    expected = np.array([[0,0,0],[.5,.5,.5],[1,1,1],[1.25,1.25,1.25],
                         [203/80]*3,[1000/80]*3,
                         np.array([1,0,0])@TO_709.T * 1000/80,
                         [.125,.25,.75]],np.float32)
    def show():
        window.presenter = Presenter(int(window.winId()),800,240)
        image = np.repeat(np.repeat(expected[None,...],100,axis=1),240,axis=0)
        window.presenter.present(image)
        QTimer.singleShot(500,verify)
    def verify():
        try:
            frame = capture(window=int(window.winId()))
            h,w = frame.shape[:2]
            actual = frame[h//2,((np.arange(8)+.5)*w/8).astype(int)]
            error = np.abs(actual-expected)
            tolerance = np.maximum(np.abs(expected)*.002,.003)
            result.update(ok=bool(np.all(error<=tolerance)),size=list(frame.shape),
                          expected=expected.tolist(),actual=actual.tolist(),
                          max_absolute_error=float(error.max()),
                          monitors=[dict(name=m.name,rect=m.rect,white_nits=m.white_nits,hdr=m.hdr) for m in monitors()])
            for mode in Mode:
                encoded = capture_to_edit(frame,mode,80)
                save_image(root/f"verified-{mode}.png",encoded,mode)
                save_image(root/f"verified-{mode}.avif",encoded,mode)
        except Exception as error:
            import traceback
            result["error"] = traceback.format_exc()
        finally:
            if window.presenter: window.presenter.close()
            (root/"windows-color-check.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
            print(json.dumps(result))
            app.exit(0 if result["ok"] else 1)
    QTimer.singleShot(100,show)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

"""Measure this tool's synthetic colour-dialog preview via FP16 WGC, not a screenshot file."""
import ctypes as C
from ctypes import wintypes as W
import json
from math import sqrt
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication
from ty_screenshot.app import STYLE
from ty_screenshot import __version__
from ty_screenshot.colour_picker import ColourPanel
from ty_screenshot.color import Mode, REC709_XYZ
from ty_screenshot.palette import PALETTE
from ty_screenshot.windows.monitor import user32, monitor_for_window
from ty_screenshot.windows.capture import capture


def main():
    user32.SetProcessDpiAwarenessContext.argtypes=[C.c_void_p]
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    app=QApplication([]);app.setStyle("Fusion");app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)
    dialog=ColourPanel((0,0,0),Mode.HDR,80)
    white_nits=monitor_for_window(int(dialog.winId())).white_nits
    dialog.show()
    cases=[(Mode.SDR,2,None),(Mode.HDR,2,150),(Mode.HDR,2,2000),
           (Mode.HDR,3,2000),(Mode.HDR,6,5000)]
    results=[]
    base_xy=None

    def chromaticity(scrgb):
        xyz=REC709_XYZ @ scrgb
        return xyz[:2] / xyz.sum()

    def next_case(index):
        nonlocal base_xy
        if index==len(cases):
            root=Path('artifacts')/f"v{__version__.replace('.','')}-colour-xy";root.mkdir(parents=True,exist_ok=True)
            (root/'preview-check.json').write_text(json.dumps({'ok':True,'cases':results},indent=2))
            dialog.close();app.exit(0);return
        mode,palette,target=cases[index]
        dialog.bind_colour((0,0,0),mode,white_nits,index)
        dialog.set_srgb(PALETTE[palette][1])
        base_xy=chromaticity(dialog.model.scrgb)
        if target is not None:
            dialog.brightness_slider.setValue(round(10000*sqrt(target/dialog.model.limit)))
        QTimer.singleShot(450,lambda:measure(index))

    def measure(index):
        try:
            frame=capture(window=int(dialog.winId()))
            rect=W.RECT();dwm=C.WinDLL('dwmapi')
            dwm.DwmGetWindowAttribute.argtypes=[W.HWND,W.DWORD,C.c_void_p,W.DWORD]
            dwm.DwmGetWindowAttribute(int(dialog.winId()),9,C.byref(rect),C.sizeof(rect))
            if (rect.right-rect.left,rect.bottom-rect.top)!=(frame.shape[1],frame.shape[0]):
                user32.GetWindowRect(int(dialog.winId()),C.byref(rect))
            # Use physical screen coordinates for the preview's native child window.
            center=QPoint(dialog.preview.width()//2,dialog.preview.height()//2)
            ratio=dialog.preview.devicePixelRatioF()
            point=W.POINT(round(center.x()*ratio),round(center.y()*ratio))
            user32.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
            if not user32.ClientToScreen(int(dialog.preview.winId()),C.byref(point)):
                raise C.WinError()
            actual=frame[point.y-rect.top,point.x-rect.left]
            expected=dialog.model.scrgb
            np.testing.assert_allclose(actual,expected,rtol=.002,atol=.003)
            actual_xy=chromaticity(actual)
            np.testing.assert_allclose(actual_xy,base_xy,rtol=0,atol=.001)
            assert not dialog.preview_error
            assert dialog.level_label.text()==f"{dialog.model.white_equivalent_luminance:,.2f} nits"
            results.append({'mode':str(dialog.model.mode),'palette':cases[index][1],
                'Y_nits':dialog.model.luminance,'expected_xy':base_xy.tolist(),
                'captured_xy':actual_xy.tolist(),
                'white_equivalent_nits':dialog.model.white_equivalent_luminance,
                'expected_scrgb':expected.tolist(),'captured_scrgb':actual.tolist()})
            QTimer.singleShot(30,lambda:next_case(index+1))
        except Exception:
            import traceback
            traceback.print_exc();dialog.close();app.exit(1)
    QTimer.singleShot(300,lambda:next_case(0))
    result=app.exec()
    print(json.dumps({'ok':result==0,'cases':results}))
    return result


if __name__=='__main__':raise SystemExit(main())

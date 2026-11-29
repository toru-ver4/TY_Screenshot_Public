"""Measure this tool's synthetic colour-dialog preview via FP16 WGC, not a screenshot file."""
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication
from ty_screenshot.app import STYLE
from ty_screenshot import __version__
from ty_screenshot.colour_picker import ColourPanel
from ty_screenshot.color import Mode
from ty_screenshot.palette import PALETTE
from ty_screenshot.windows.monitor import user32, monitor_for_window
from ty_screenshot.windows.capture import capture


def main():
    user32.SetProcessDpiAwarenessContext.argtypes=[C.c_void_p]
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    app=QApplication([]);app.setStyle("Fusion");app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)
    dialog=ColourPanel((0,0,0),Mode.HDR,80)
    dialog.model.white_nits=monitor_for_window(int(dialog.winId())).white_nits
    dialog.show()
    cases=[(Mode.SDR,2,None),(Mode.HDR,2,None),(Mode.HDR,3,.4),(Mode.HDR,6,.7)]
    results=[]

    def next_case(index):
        if index==len(cases):
            root=Path('artifacts')/f"v{__version__.replace('.','')}-colour";root.mkdir(parents=True,exist_ok=True)
            (root/'preview-check.json').write_text(json.dumps({'ok':True,'cases':results},indent=2))
            dialog.close();app.exit(0);return
        mode,palette,jz=cases[index]
        from ty_screenshot.palette import ColourChoice
        dialog.model=ColourChoice((0,0,0),mode,dialog.model.white_nits)
        dialog.set_srgb(PALETTE[palette][1])
        if jz is not None:dialog.model.set_lightness(jz);dialog.sync_result()
        QTimer.singleShot(450,lambda:measure(index))

    def measure(index):
        try:
            frame=capture(window=int(dialog.winId()))
            rect=W.RECT();dwm=C.WinDLL('dwmapi')
            dwm.DwmGetWindowAttribute.argtypes=[W.HWND,W.DWORD,C.c_void_p,W.DWORD]
            dwm.DwmGetWindowAttribute(int(dialog.winId()),9,C.byref(rect),C.sizeof(rect))
            if (rect.right-rect.left,rect.bottom-rect.top)!=(frame.shape[1],frame.shape[0]):
                user32.GetWindowRect(int(dialog.winId()),C.byref(rect))
            point=dialog.preview.mapToGlobal(QPoint(dialog.preview.width()//2,dialog.preview.height()//2))
            ratio=dialog.devicePixelRatioF()
            actual=frame[round(point.y()*ratio)-rect.top,round(point.x()*ratio)-rect.left]
            expected=dialog.model.scrgb
            np.testing.assert_allclose(actual,expected,rtol=.002,atol=.003)
            assert not dialog.preview_error
            assert dialog.level_label.text()==f"{dialog.model.white_equivalent_luminance:,.2f} nits"
            results.append({'mode':str(dialog.model.mode),'palette':cases[index][1],
                'jz':dialog.model.jz,'Y_nits':dialog.model.luminance,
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

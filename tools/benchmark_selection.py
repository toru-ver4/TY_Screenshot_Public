"""Time the real fullscreen selection renderer using synthetic FP16-range pixels."""
import argparse
import ctypes as C
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from ty_screenshot import selection
from ty_screenshot.windows.monitor import monitors,user32


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    user32.SetProcessDpiAwarenessContext.argtypes=[C.c_void_p]
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    app=QApplication([]);app.setQuitOnLastWindowClosed(False)
    snapshots=[]
    for m in monitors():
        w,h=m.rect[2]-m.rect[0],m.rect[3]-m.rect[1]
        rgb=np.broadcast_to(np.linspace(0,8,w,dtype=np.float32)[None,:,None],(h,w,3))
        snapshots.append((m,rgb))
    overlay=selection.SelectionOverlay(snapshots)
    overlay.original[400:600,450:650]=[12.5,-.25,.5]
    overlay.schedule=lambda:None
    overlay.press=np.array([100,200]);overlay.refining=False
    position=np.array([1000,700])
    selection.cursor_position=lambda:position+overlay.origin
    samples=[]
    def frame(index):
        nonlocal position
        position=np.array([1000+(index*47)%1600,700+(index*19)%800])
        overlay.position=position.copy()
        overlay.selection=np.concatenate((overlay.press,position))
        start=time.perf_counter()
        overlay.draw()
        elapsed=(time.perf_counter()-start)*1000
        if index>=4:samples.append(elapsed)
        if index<33:
            QTimer.singleShot(0,lambda:frame(index+1))
        else:QTimer.singleShot(120,finish)

    def finish():
        try:
            from ty_screenshot.windows.capture import capture
            actual=capture(window=int(overlay.winId()))
            px=min(int(position[0])+32,overlay.width_px-144)
            py=min(int(position[1])+32,overlay.height_px-144)
            points=[(20,160),(500,500),(int(position[0])-1,300),(px+2,py+2),(px+75,py+75)]
            expected=np.array([overlay._frame_cache.frame[y,x,:3] for x,y in points],np.float32)
            measured=np.array([actual[y,x] for x,y in points])
            np.testing.assert_allclose(measured,expected,rtol=.002,atol=.003)
            result={'frames':len(samples),'size':[int(overlay.width_px),int(overlay.height_px)],
                    'draw_ms_median':float(np.median(samples)),
                    'draw_ms_p95':float(np.percentile(samples,95)),
                    'draw_ms_min':float(np.min(samples)), 'samples_ms':samples,
                    'fp16_display_ok':True,'expected_scrgb':expected.tolist(),
                    'captured_scrgb':measured.tolist()}
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(json.dumps(result,indent=2))
            print(json.dumps({k:v for k,v in result.items() if k!='samples_ms'}))
            overlay.dispose();app.exit(0)
        except Exception:
            import traceback
            traceback.print_exc();overlay.dispose();app.exit(1)
    QTimer.singleShot(200,lambda:frame(0))
    return app.exec()


if __name__=='__main__':raise SystemExit(main())

"""Deterministic diagnostic inside the compiled application.

Only the app's own synthetic window is captured. No desktop image is saved.
"""
import ctypes as C
from ctypes import wintypes as W
import json
import logging

import numpy as np
from PySide6.QtCore import QTimer

from .color import Mode, TO_709, edit_to_display
from .document import Annotation, Document, demo_document
from .export import save_image
from .raster import render
from .windows.monitor import user32


def schedule_capture_check(editor,application,folder):
    demo=demo_document()
    raw=demo.original.copy()
    raw[400:500,20:220]=np.array([1,0,0],np.float32)@TO_709.T * 1000/80
    doc=Document(raw,203,Mode.HDR,annotations=demo.annotations)
    doc.annotations.extend([
        Annotation("arrow",(900,460),(620,460),(220,220,220),width=8),
        Annotation("text",(280,410),(590,480),(220,220,220),text="HDR Text",font_size=42)])
    editor.set_document(doc)
    samples=[(90+i*156,170) for i in range(6)]+[(120,450)]
    report={"ok":False,"modes":{},"packaged": "__compiled__" in globals()}

    def finish(success):
        editor.hide()
        report["ok"]=success
        (folder/"capture-check.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        editor.hotkeys.close()
        editor.canvas.shutdown()
        QTimer.singleShot(0,lambda:application.exit(0 if success else 1))

    def check(index):
        try:
            from .windows.capture import capture
            mode=(Mode.HDR,Mode.SDR)[index]
            frame=capture(window=int(editor.winId()))
            fh,fw=frame.shape[:2]
            outer=W.RECT()
            user32.GetWindowRect(int(editor.winId()),C.byref(outer))
            visible=W.RECT()
            dwm=C.WinDLL("dwmapi")
            dwm.DwmGetWindowAttribute.argtypes=[W.HWND,W.DWORD,C.c_void_p,W.DWORD]
            dwm.DwmGetWindowAttribute(int(editor.winId()),9,C.byref(visible),C.sizeof(visible))
            origin=next((r for r in (visible,outer)
                         if (r.right-r.left,r.bottom-r.top)==(fw,fh)),None)
            if origin is None:
                raise RuntimeError(f"WGCの画像寸法とウィンドウ座標が一致しません: {fw}x{fh}")
            top_left=W.POINT(0,0)
            user32.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
            if not user32.ClientToScreen(int(editor.canvas.winId()),C.byref(top_left)):
                raise C.WinError()
            zoom,image_origin=editor.canvas.transform()
            expected=[]
            actual=[]
            base=doc.base()
            white=editor.canvas._display[1]
            for x,y in samples:
                local=image_origin+(np.array([x,y])+.5)*zoom
                px=int(np.floor(top_left.x-origin.left+local[0]))
                py=int(np.floor(top_left.y-origin.top+local[1]))
                expected.append(edit_to_display(base[y,x],mode,white))
                actual.append(frame[py,px])
            editor.hide()
            expected=np.asarray(expected)
            actual=np.asarray(actual)
            error=np.abs(expected-actual)
            tolerance=np.maximum(np.abs(expected)*.002,.003)
            ok=bool(np.all(error<=tolerance))
            report["modes"][str(mode)]={"ok":ok,"frame_size":[fw,fh],
                "display_white_nits":white,"expected_scrgb":expected.tolist(),
                "captured_scrgb":actual.tolist(),"max_absolute_error":float(error.max())}
            if not ok:
                raise AssertionError(f"{mode}: 表示→WGCの値がFP16許容範囲を超えました。")
            pixels=render(doc)
            save_image(folder/f"capture-verified-{mode}.png",pixels,mode)
            save_image(folder/f"capture-verified-{mode}.avif",pixels,mode)
            # Exercise the editor's actual copy action and native clipboard in
            # the compiled build, including both annotated mode conversions.
            from PySide6.QtGui import QImage,QColorSpace
            from .clipboard import clipboard_image
            before_mode=doc.mode
            editor.copy_image()
            copied=application.clipboard().image().convertToFormat(QImage.Format.Format_RGB888)
            expected_copy=clipboard_image(doc)
            assert copied.colorSpace()==QColorSpace(QColorSpace.NamedColorSpace.SRgb)
            assert copied.size()==expected_copy.size()
            def rgb_bytes(image):
                rows=np.frombuffer(image.constBits(),np.uint8).reshape(image.height(),image.bytesPerLine())
                return rows[:,:image.width()*3].copy()
            np.testing.assert_array_equal(rgb_bytes(copied),rgb_bytes(expected_copy))
            assert doc.mode==before_mode
            report["modes"][str(mode)]["clipboard_srgb_ok"]=True
            if index==0:
                doc.change_mode(Mode.SDR)
                editor.canvas.invalidate()
                editor.changed()
                editor.show()
                QTimer.singleShot(400,lambda:check(1))
            else:
                finish(True)
        except Exception as error:
            logging.exception("Compiled capture check failed")
            report["error"]=str(error)
            finish(False)

    QTimer.singleShot(400,lambda:check(0))

"""Flatten the current edit to an explicitly tagged, SDR sRGB clipboard image."""
import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QMimeData
from PySide6.QtGui import QColorSpace, QImage

from .color import Mode, capture_to_edit, edit_to_display, quantize
from .raster import canvas_bounds, render


def composite_srgb(document, *, encoded=None):
    if encoded is None:
        encoded=render(document)
    if document.mode==Mode.SDR:
        return encoded
    # Match the existing SDR conversion's reference white. Convert the composed
    # PQ pixels, including annotations, to linear BT.709 before clipping.
    white=document.capture_white_nits
    if isinstance(white,np.ndarray) and white.shape != encoded.shape[:2]:
        left,top,right,bottom=canvas_bounds(document)
        w,h=document.size
        white=np.pad(white,((-top,bottom-h),(-left,right-w)),mode="edge")
    rgb=capture_to_edit(edit_to_display(encoded[...,:3],Mode.HDR),Mode.SDR,white)
    if encoded.shape[2] == 4:
        return np.concatenate((rgb,encoded[...,3:]),axis=-1)
    return rgb


def clipboard_image(document, *, encoded=None):
    pixels=np.ascontiguousarray(quantize(composite_srgb(document, encoded=encoded),8))
    h,w,channels=pixels.shape
    fmt=QImage.Format.Format_RGBA8888 if channels == 4 else QImage.Format.Format_RGB888
    image=QImage(pixels.data,w,h,w*channels,fmt).copy()
    image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    return image


def clipboard_mime(document, *, encoded=None):
    image=clipboard_image(document, encoded=encoded)
    # Native bitmap data covers Paint/Office/etc.; PNG covers apps requesting an
    # encoded image. Both are SDR and include the exact same flattened edit.
    payload=QByteArray()
    buffer=QBuffer(payload)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise RuntimeError("クリップボード画像を準備できませんでした。")
    if not image.save(buffer,"PNG"):
        raise RuntimeError("クリップボード用PNGを生成できませんでした。")
    buffer.close()
    mime=QMimeData()
    mime.setImageData(image)
    mime.setData("image/png",payload)
    mime.setData('application/x-qt-windows-mime;value="PNG"',payload)
    return mime

import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import numpy as np
import pytest
from PySide6.QtGui import QColorSpace, QImage
from PySide6.QtWidgets import QApplication
from ty_screenshot.clipboard import clipboard_image, clipboard_mime, composite_srgb
from ty_screenshot.color import Mode, srgb_decode, srgb_encode
from ty_screenshot.document import Annotation, Document
from ty_screenshot.raster import canvas_bounds, render


@pytest.fixture(scope="module",autouse=True)
def qt():
    app=QApplication.instance() or QApplication([])
    yield app


def pixels(image):
    rgb=image.convertToFormat(QImage.Format.Format_RGB888)
    rows=np.frombuffer(rgb.constBits(),np.uint8).reshape(rgb.height(),rgb.bytesPerLine())
    return rows[:,:rgb.width()*3].reshape(rgb.height(),rgb.width(),3).copy()


def test_sdr_copy_flattens_annotations_and_border_without_mutating_document():
    doc=Document(np.full((30,40,3),.123456,np.float32),80,Mode.SDR)
    doc.add(Annotation("rectangle",(5,5),(25,25),(23,76,190),4))
    doc.border=3
    doc.border_color=(90,80,70)
    before=(doc.mode,doc.revision,doc.original.copy())
    image=clipboard_image(doc)
    expected=np.rint(render(doc)*255).astype(np.uint8)
    np.testing.assert_array_equal(pixels(image),expected)
    assert image.size().width()==46 and image.size().height()==36
    assert image.colorSpace()==QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    assert doc.mode==before[0] and doc.revision==before[1]
    np.testing.assert_array_equal(doc.original,before[2])


def test_hdr_copy_converts_composited_pq_then_clips_with_capture_white():
    # Neutral 80/160/1000 nits with SDR white at 160 nits.
    source=np.array([[[1,1,1],[2,2,2],[12.5,12.5,12.5]]],np.float32)
    doc=Document(source,160,Mode.HDR)
    actual=composite_srgb(doc)
    expected=srgb_encode(np.array([[[.5,.5,.5],[1,1,1],[1,1,1]]],np.float32))
    np.testing.assert_allclose(actual,expected,atol=2e-5)
    assert doc.mode==Mode.HDR


def test_hdr_annotations_are_present_in_clipped_srgb_copy():
    doc=Document(np.zeros((40,60,3)),80,Mode.HDR)
    doc.add(Annotation("rectangle",(8,8),(50,30),(255,255,255),4))
    copied=pixels(clipboard_image(doc))
    np.testing.assert_array_equal(copied[8,20],[255,255,255])
    np.testing.assert_array_equal(copied[20,20],[0,0,0])


def test_hdr_copy_white_map_and_expanded_border():
    doc=Document(np.ones((4,6,3)),np.full((4,6),160),Mode.HDR)
    doc.border=2
    doc.border_color=(255,255,255)
    image=clipboard_image(doc)
    assert pixels(image).shape==(8,10,3)
    np.testing.assert_array_equal(pixels(image)[0,0],[255,255,255])


def test_clipboard_has_native_bitmap_and_tagged_srgb_png():
    doc=Document(np.ones((4,6,3)),80,Mode.SDR)
    mime=clipboard_mime(doc)
    assert mime.hasImage()
    assert mime.hasFormat("image/png")
    assert mime.hasFormat('application/x-qt-windows-mime;value="PNG"')
    decoded=QImage.fromData(mime.data("image/png"),"PNG")
    assert not decoded.isNull()
    assert decoded.colorSpace()==QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    np.testing.assert_array_equal(pixels(decoded),255)


def test_hdr_overflow_keeps_alpha_and_aligns_capture_white_map():
    white = np.tile(np.linspace(80,160,40,dtype=np.float32), (30,1))
    doc = Document(np.ones((30,40,3)),white,Mode.HDR,border=1)
    doc.add(Annotation("rectangle",(-10.5,-5),(25,20),width=3))
    copied = composite_srgb(doc)
    encoded = render(doc)
    np.testing.assert_array_equal(copied[...,3], encoded[...,3])
    left,top,_,_=canvas_bounds(doc)
    np.testing.assert_allclose(copied[29-top,-left:40-left,:3],
                               srgb_encode(80/white[-1,:,None]).repeat(3, axis=1),atol=2e-5)
    mime = clipboard_mime(doc)
    decoded = QImage.fromData(mime.data("image/png"),"PNG")
    assert decoded.hasAlphaChannel() and mime.imageData().hasAlphaChannel()
    assert decoded.pixelColor(0,decoded.height()-1).alpha() == 0
    assert decoded.pixelColor(20,20).alpha() == 255

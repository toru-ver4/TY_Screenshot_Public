import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from ty_screenshot.color import Mode
from ty_screenshot.document import Annotation, Document
from ty_screenshot.raster import render, box_blur, canvas_bounds


@pytest.fixture(scope="module",autouse=True)
def qt():
    app = QApplication.instance() or QApplication([])
    yield app


def test_annotation_compositing_does_not_quantize_background():
    source = np.full((100,160,3),1.234567,np.float32)
    doc = Document(source,mode=Mode.HDR)
    base = doc.base()
    doc.add(Annotation("rectangle",(20,20),(80,80),(13,27,99),4))
    actual = render(doc)
    np.testing.assert_array_equal(actual[90,150],base[90,150])
    np.testing.assert_allclose(actual[20,50],[13/255,27/255,99/255],atol=1e-6)


@pytest.mark.parametrize("kind",["arrow","rectangle","step","text","callout","blur"])
def test_all_required_tools_render_and_undo(kind):
    source = np.zeros((120,220,3),np.float32)
    source[:,110:] = 2
    doc = Document(source,mode=Mode.HDR)
    base = render(doc)
    a = Annotation(kind,(30,35),(190,90),(140,90,30),text="日本語 Text",number=12)
    doc.add(a)
    actual = render(doc)
    assert np.isfinite(actual).all()
    assert np.any(actual != base)
    assert doc.undo()
    np.testing.assert_array_equal(render(doc),base)
    assert doc.redo()
    np.testing.assert_array_equal(render(doc),actual)


def test_border_expands_canvas_and_preserves_image():
    doc = Document(np.ones((20,30,3)),mode=Mode.HDR)
    base = render(doc)
    doc.border = 7
    doc.border_color = (22,33,44)
    actual = render(doc)
    assert actual.shape == (34,44,3)
    np.testing.assert_array_equal(actual[7:-7,7:-7],base)
    np.testing.assert_allclose(actual[0,0],np.array([22,33,44])/255,atol=1e-7)


def test_blur_preserves_constant_without_8bit_quantization():
    rgb = np.full((41,57,3),.12345678,np.float32)
    np.testing.assert_allclose(box_blur(rgb,8),rgb,atol=1e-7)


def test_overflow_includes_arrowhead_and_stroke_with_straight_alpha():
    doc = Document(np.full((30,40,3),.5,np.float32),mode=Mode.HDR,border=2)
    before = render(doc)
    a = Annotation("arrow",(5,15),(-3.25,15),(240,40,10),width=10)
    preview = render(doc, a)
    doc.add(a)
    image = render(doc)
    np.testing.assert_array_equal(image, preview)
    left, top, right, bottom = canvas_bounds(doc)
    assert (left, right) == (-9, 42)
    assert top < -2 and bottom > 32
    assert image[0,0,3] == 0
    assert image[15-top,-4-left,3] == 1
    np.testing.assert_array_equal(image[25-top,4-left,:3], before[27,6])
    assert image[31-top,30-left,3] == 1
    edge = image[(image[...,3] > 0) & (image[...,3] < 1)]
    assert len(edge)
    np.testing.assert_allclose(edge[:,:3], np.broadcast_to(np.array(a.color)/255, edge[:,:3].shape), atol=1e-7)
    assert doc.undo()
    np.testing.assert_array_equal(render(doc), before)
    assert doc.redo()
    np.testing.assert_array_equal(render(doc), image)


@pytest.mark.parametrize("kind", ["text", "callout", "blur"])
def test_moved_viewport_preview_respects_layer_order(kind):
    from dataclasses import replace
    from ty_screenshot.viewport_edit import ViewportEdit

    source = np.zeros((110,170,3), np.float32)
    source[:, 75:] = 1
    doc = Document(source)
    lower = Annotation("rectangle",(15,25),(145,91),(0,255,0),width=5)
    original = Annotation(kind,(12,18),(100,74),(255,0,0),width=3,
                          text="Text",font_size=20,blur_radius=3)
    upper = Annotation("rectangle",(72,21),(148,85),(0,0,255),width=6)
    upper_blur = Annotation("blur",(102,53),(134,90),blur_radius=2)
    doc.annotations = [lower, original, upper, upper_blur]
    preview = ViewportEdit(doc, doc.base(), 1, doc.size, 1, (0,0), 80, .025,
                           original.blur_radius if kind == "blur" else None)
    moved = replace(original)
    moved.move(34,9)
    _, encoded = preview.draw(moved)
    doc.annotations[1] = moved
    # Viewport blur uses float32 accumulation, while the final render uses float64.
    np.testing.assert_allclose(encoded[..., :3], render(doc), atol=1e-5)

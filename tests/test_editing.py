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


@pytest.mark.parametrize("kind",["arrow","rectangle","highlighter","step","text","callout","blur"])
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


@pytest.mark.parametrize("kind", ["text", "callout", "highlighter", "blur"])
def test_moved_viewport_preview_respects_layer_order(kind):
    from dataclasses import replace
    from ty_screenshot.viewport_edit import ViewportEdit

    source = np.zeros((110,170,3), np.float32)
    source[:, 75:] = 1
    doc = Document(source)
    lower = Annotation("rectangle",(15,25),(145,91),(0,255,0),width=5)
    original = Annotation(kind,(12,18),(100,74),(255,0,0),width=3,
                          text="Text",font_size=20,blur_radius=3,opacity=.5)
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


@pytest.mark.parametrize("mode", [Mode.SDR, Mode.HDR])
@pytest.mark.parametrize("kind", ["arrow", "rectangle", "step", "text", "callout"])
def test_opacity_is_applied_once_to_the_whole_annotation(kind, mode):
    doc = Document(np.full((120, 160, 3), .25, np.float32), mode=mode)
    base = doc.base()
    annotation = Annotation(kind, (40, 30), (120, 80), (230, 142, 47), text="Text")
    opaque = render(doc, annotation, base=base)
    assert np.any(opaque != base)
    annotation.opacity = .5
    np.testing.assert_allclose(render(doc, annotation, base=base), (opaque+base)*.5, atol=1e-7)
    annotation.opacity = 0
    np.testing.assert_array_equal(render(doc, annotation, base=base), base)


def test_highlighter_paints_inside_and_outside_the_capture():
    doc = Document(np.zeros((20, 20, 3), np.float32))
    annotation = Annotation("highlighter", (8, 10), (-4, 4), (255, 255, 0), opacity=.5)
    image = render(doc, annotation)
    assert canvas_bounds(doc, annotation) == (-4, 0, 20, 20)
    np.testing.assert_array_equal(image[6, 1], (1, 1, 0, .5))
    np.testing.assert_array_equal(image[6, 6], (0, 0, 0, 1))
    np.testing.assert_array_equal(image[10, 1], (0, 0, 0, 0))


def test_sdr_highlighter_preserves_black_text_and_tints_white():
    doc = Document(np.zeros((12, 24, 3), np.float32))
    base = np.zeros_like(doc.original)
    base[:, 8:16] = .2
    base[:, 16:] = 1
    marker = Annotation("highlighter", (0, 0), doc.size, (255, 64, 64), opacity=.5)
    result = render(doc, marker, base=base)
    np.testing.assert_array_equal(result[4, 4], (0, 0, 0))
    np.testing.assert_allclose(result[4, 10], (.2, .2*.5*(1+64/255), .2*.5*(1+64/255)))
    np.testing.assert_allclose(result[4, 18], (1, .5*(1+64/255), .5*(1+64/255)))


def test_hdr_highlighter_attenuates_linear_light_without_raising_black():
    from ty_screenshot.color import pq_decode_nits, pq_encode_nits

    doc = Document(np.zeros((12, 24, 3), np.float32), mode=Mode.HDR)
    nits = np.zeros_like(doc.original)
    nits[:, 8:16] = 100
    nits[:, 16:] = 1000
    marker = Annotation("highlighter", (0, 0), doc.size, tuple(pq_encode_nits([100, 10, 0])*255), opacity=.5)
    result = pq_decode_nits(render(doc, marker, base=pq_encode_nits(nits)))
    np.testing.assert_array_equal(result[4, 4], (0, 0, 0))
    np.testing.assert_allclose(result[4, 10], (100, 55, 50), rtol=1e-4)
    np.testing.assert_allclose(result[4, 18], (1000, 550, 500), rtol=1e-4)


@pytest.mark.parametrize("kind", ["rectangle", "highlighter", "blur", "callout", "text"])
def test_resize_uses_crop_when_the_upper_layers_do_not_blur(kind, monkeypatch):
    from dataclasses import replace
    from ty_screenshot.color import edit_to_display
    from ty_screenshot.viewport_edit import ViewportEdit

    doc = Document(np.full((240, 400, 3), .25, np.float32))
    obj = Annotation(kind, (30, 35), (145, 120), text="Resize", opacity=.5)
    upper = Annotation("highlighter", (60, 60), (215, 95), (255, 64, 64), opacity=.5)
    remote_blur = Annotation("blur", (320, 160), (392, 224), blur_radius=3)
    doc.annotations = [obj, upper, remote_blur]
    viewport = ViewportEdit(doc, doc.base(), 0, doc.size, 1, (0,0), 80, .025,
                            obj.blur_radius if kind == "blur" else None)
    resized = replace(obj, end=(165, 130))
    doc.annotations[0] = resized
    frame, pixels = viewport.draw(resized)
    expected = render(doc)
    np.testing.assert_allclose(pixels[..., :3], expected, atol=3e-5)
    np.testing.assert_allclose(frame[..., :3], edit_to_display(expected, Mode.SDR).astype(np.float16), atol=.00025)

    paint = viewport.paint
    def bounded_paint(pixels, *args, **kwargs):
        assert pixels.shape[0] < doc.size[1] and pixels.shape[1] < doc.size[0]
        paint(pixels, *args, **kwargs)
    monkeypatch.setattr(viewport, "paint", bounded_paint)
    _, pixels = viewport.draw(resized, read_pixels=False)
    assert pixels is None

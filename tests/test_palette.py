import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import numpy as np
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from ty_screenshot.color import Mode, srgb_decode, edit_to_display
from ty_screenshot.palette import PALETTE, ColourChoice, decode_colour
from ty_screenshot.colour_picker import ColourPanel
from ty_screenshot.document import Annotation, Document
from ty_screenshot.raster import render
from ty_screenshot.export import save_image


def chromaticity(rgb, matrix):
    xyz = rgb @ matrix.T
    return xyz[:2] / xyz.sum()


@pytest.mark.parametrize("white",[80.,160.,480.])
@pytest.mark.parametrize("name,rgb",PALETTE)
def test_hdr_palette_matches_sdr_colour_and_luminance(name,rgb,white):
    choice=ColourChoice((0,0,0),Mode.HDR,white)
    choice.set_srgb(rgb)
    # Same absolute BT.709/scRGB signal as the SDR palette on this display.
    expected=srgb_decode(np.array(rgb)/255)*(white/80)
    np.testing.assert_allclose(choice.scrgb,expected,atol=3e-6)
    np.testing.assert_allclose(edit_to_display(np.array(choice.codes)/255,Mode.HDR),
                               expected,atol=.0003)


@pytest.mark.parametrize("mode",[Mode.SDR,Mode.HDR])
@pytest.mark.parametrize("index",[2,3,6,7])
def test_brightness_preserves_xy_and_scales_y(mode, index):
    choice = ColourChoice((0, 0, 0), mode, 80)
    choice.set_srgb(PALETTE[index][1])
    base_peak = choice.white_equivalent_luminance
    base_y = choice.luminance
    xy = chromaticity(choice.rgb, choice.matrix)

    for fraction in (.01, .08, .25, .5, .8, 1, 0, .25):
        target = fraction * choice.limit
        choice.set_white_equivalent_luminance(target)
        rgb = decode_colour(choice.codes, mode, 80)
        assert rgb.max() == pytest.approx(target, abs=1e-8)
        assert choice.luminance == pytest.approx(base_y * target / base_peak)
        if target:
            np.testing.assert_allclose(chromaticity(rgb, choice.matrix), xy, atol=1e-12, rtol=0)
        else:
            np.testing.assert_array_equal(rgb, 0)


@pytest.mark.parametrize("rgb",[(0,0,0),(164,164,164),(255,255,255)])
def test_neutrals_remain_neutral_and_black_can_be_lightened(rgb):
    choice=ColourChoice((0,0,0),Mode.HDR,80);choice.set_srgb(rgb)
    choice.set_white_equivalent_luminance(2000)
    np.testing.assert_allclose(choice.rgb,choice.rgb[0],atol=1e-9)
    assert choice.luminance>203
    choice.set_white_equivalent_luminance(0)
    np.testing.assert_array_equal(choice.rgb,0)


@pytest.mark.parametrize("suffix",[".png",".avif"])
def test_hdr_output_retains_fractional_pq_codes_and_saved_pixels(tmp_path,suffix):
    app=QApplication.instance() or QApplication([])
    choice=ColourChoice((0,0,0),Mode.HDR,80);choice.set_srgb(PALETTE[2][1]);choice.set_white_equivalent_luminance(2000)
    assert not np.allclose(choice.codes,np.rint(choice.codes),atol=.01)
    doc=Document(np.zeros((30,100,3)),mode=Mode.HDR)
    doc.annotations=[Annotation("rectangle",(5,5),(90,25),choice.codes,4)]
    pixels=render(doc)
    np.testing.assert_allclose(pixels[5,30],np.array(choice.codes)/255,atol=1e-7)
    assert choice.luminance>203
    if suffix==".avif":
        import shutil
        from ty_screenshot.export import codec_tool
        if not shutil.which('ffmpeg') or not codec_tool('avifenc'):
            pytest.skip('AVIF integration requires libavif and FFmpeg')
    path=tmp_path/f'colour{suffix}';save_image(path,pixels,Mode.HDR)
    if suffix==".png":
        from test_export import chunks
        import zlib
        data=chunks(path.read_bytes());rows=np.frombuffer(zlib.decompress(data[b'IDAT']),np.uint8).reshape(30,601)
        saved=rows[:,1:].copy().view('>u2').reshape(30,100,3)
        maximum,tolerance=65535,5e-5
    else:
        import subprocess
        decoded=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','rawvideo',
            '-pix_fmt','gbrp10le','-'],capture_output=True,check=True).stdout
        planes=np.frombuffer(decoded,'<u2').reshape(3,30,100)
        saved=np.stack((planes[2],planes[0],planes[1]),axis=-1)
        maximum,tolerance=1023,.002
    np.testing.assert_array_equal(saved[5,30],np.rint(pixels[5,30]*maximum).astype(np.uint16))
    restored=decode_colour(saved[5,30].astype(np.float64)/maximum*255,Mode.HDR,80)
    np.testing.assert_allclose(chromaticity(restored, choice.matrix),
                               chromaticity(choice.rgb, choice.matrix), atol=tolerance, rtol=0)


def test_inline_panel_palette_hex_and_brightness():
    app=QApplication.instance() or QApplication([])
    initial=(172.1234,42.5678,42.1111)
    d=ColourPanel(initial,Mode.HDR,160)
    assert d.selected_colour==initial
    assert len(d.palette_buttons)==8
    d.palette_buttons[2].click()
    assert d.hex_edit.text()=="#E80808"
    xy = chromaticity(d.model.rgb, d.model.matrix)
    base_codes = d.selected_colour
    for position in (1225, 4472, 10000, 0, 4472):
        d.brightness_slider.setValue(position)
        rgb = decode_colour(d.selected_colour, Mode.HDR, 160)
        level = (position / 10000)**2 * 10000
        assert rgb.max() == pytest.approx(level, abs=1e-8)
        assert d.brightness_slider.value() == position
        assert d.level_label.text() == f"{level:,.2f} nits"
        if level:
            np.testing.assert_allclose(chromaticity(rgb, d.model.matrix), xy, atol=1e-12, rtol=0)
    next(button for button in d.findChildren(QPushButton)
         if button.text() == "基準色の明るさに戻す").click()
    np.testing.assert_allclose(d.selected_colour, base_codes, atol=1e-12, rtol=0)
    d.hex_edit.selectAll()
    QTest.keyClicks(d.hex_edit, '#199CF4')
    d.hex_edited()
    np.testing.assert_array_equal(d.model.base_codes,[25,156,244])
    d.shutdown()
    d.deleteLater()


@pytest.mark.parametrize("mode,white,codes,expected",[
    (Mode.SDR,80,(255,0,0),80),
    (Mode.SDR,160,(0,255,0),160),
    (Mode.SDR,80,(0,0,255),80),
    (Mode.HDR,80,(255,0,0),10000),
    (Mode.HDR,80,(0,255,0),10000),
    (Mode.HDR,80,(0,0,255),10000),
    (Mode.HDR,80,(0,0,0),0),
])
def test_white_equivalent_uses_largest_linear_component(mode,white,codes,expected):
    choice=ColourChoice(codes,mode,white)
    before=choice.codes
    assert choice.white_equivalent_luminance==pytest.approx(expected,abs=1e-8)
    if expected:
        assert choice.luminance < choice.white_equivalent_luminance
    assert choice.codes==before


def test_dialog_displays_white_equivalent_instead_of_red_luminance():
    app=QApplication.instance() or QApplication([])
    dialog=ColourPanel((255,0,0),Mode.SDR,80)
    assert dialog.model.luminance==pytest.approx(17.01112,abs=.00001)
    assert dialog.level_label.text()=="80.00 nits"
    dialog.shutdown();dialog.deleteLater()


@pytest.mark.parametrize("codes",[(255,0,0),(0,255,0),(0,0,255)])
def test_entire_brightness_slider_keeps_pq_components_within_limit(codes):
    choice=ColourChoice(codes,Mode.HDR,80)
    primary = decode_colour(codes, Mode.HDR, 80) / choice.limit
    for level in np.linspace(0, choice.limit, 101):
        choice.set_white_equivalent_luminance(level)
        assert np.isfinite(choice.codes).all()
        assert np.all(np.asarray(choice.codes)>=0) and np.all(np.asarray(choice.codes)<=255)
        rgb = decode_colour(choice.codes, Mode.HDR, 80)
        np.testing.assert_allclose(rgb, primary * level, atol=1e-8, rtol=0)

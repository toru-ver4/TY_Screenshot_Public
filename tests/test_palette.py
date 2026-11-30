import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from ty_screenshot.color import Mode, srgb_decode, edit_to_display
from ty_screenshot.palette import (PALETTE, ColourChoice, xyz_to_jzazbz,
    jzazbz_to_xyz, decode_colour, max_lightness)
from ty_screenshot.colour_picker import ColourPanel
from ty_screenshot.document import Annotation, Document
from ty_screenshot.raster import render
from ty_screenshot.export import save_image


def test_jzazbz_published_reference_and_absolute_units():
    # Independent Colour/Safdar2017 reference vector, XYZ in absolute cd/m².
    xyz=np.array([.20654008,.12197225,.05136952])
    expected=[.00535048,.00924302,.00526007]
    np.testing.assert_allclose(xyz_to_jzazbz(xyz),expected,atol=5e-9)
    np.testing.assert_allclose(jzazbz_to_xyz(expected),xyz,atol=4e-7)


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
def test_brightness_preserves_jz_hue_inside_and_outside_gamut(mode,index):
    choice=ColourChoice((0,0,0),mode,80)
    choice.set_srgb(PALETTE[index][1])
    hue=np.arctan2(choice.anchor[2],choice.anchor[1])
    original=choice.anchor.copy()
    compressed=False
    for fraction in (.01,.08,.25,.5,.8,.97):
        target=fraction*max_lightness(mode,80)
        choice.set_lightness(target)
        actual=xyz_to_jzazbz(decode_colour(choice.codes,mode,80)@choice.matrix.T)
        assert np.isfinite(actual).all()
        assert np.all(choice.rgb>=0) and np.all(choice.rgb<=choice.limit)
        assert actual[0]==pytest.approx(target,abs=2e-10)
        if np.linalg.norm(actual[1:])>1e-6:
            difference=np.angle(np.exp(1j*(np.arctan2(actual[2],actual[1])-hue)))
            assert abs(difference)<1e-7
        compressed |= choice.gamut_reduced
    assert compressed
    # Reversing the slider uses the original anchor, avoiding cumulative drift.
    choice.set_lightness(original[0])
    np.testing.assert_allclose(xyz_to_jzazbz(choice.rgb@choice.matrix.T),original,atol=3e-10)


@pytest.mark.parametrize("rgb",[(0,0,0),(164,164,164),(255,255,255)])
def test_neutrals_remain_neutral_and_black_can_be_lightened(rgb):
    choice=ColourChoice((0,0,0),Mode.HDR,80);choice.set_srgb(rgb)
    choice.set_lightness(.4)
    np.testing.assert_allclose(choice.rgb,choice.rgb[0],atol=1e-9)
    assert choice.luminance>203
    choice.set_lightness(0)
    np.testing.assert_array_equal(choice.rgb,0)


@pytest.mark.parametrize("suffix",[".png",".avif"])
def test_hdr_output_retains_fractional_pq_codes_and_saved_pixels(tmp_path,suffix):
    app=QApplication.instance() or QApplication([])
    choice=ColourChoice((0,0,0),Mode.HDR,80);choice.set_srgb(PALETTE[2][1]);choice.set_lightness(.4)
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
        maximum,tolerance=65535,.01
    else:
        import subprocess
        decoded=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','rawvideo',
            '-pix_fmt','gbrp10le','-'],capture_output=True,check=True).stdout
        planes=np.frombuffer(decoded,'<u2').reshape(3,30,100)
        saved=np.stack((planes[2],planes[0],planes[1]),axis=-1)
        maximum,tolerance=1023,.2
    np.testing.assert_array_equal(saved[5,30],np.rint(pixels[5,30]*maximum).astype(np.uint16))
    restored=decode_colour(saved[5,30].astype(np.float64)/maximum*255,Mode.HDR,80)
    jab=xyz_to_jzazbz(restored@choice.matrix.T)
    hue_error=np.degrees(np.angle(np.exp(1j*(np.arctan2(jab[2],jab[1])-
        np.arctan2(choice.anchor[2],choice.anchor[1])))))
    assert abs(hue_error)<tolerance


def test_inline_panel_palette_hex_and_brightness():
    app=QApplication.instance() or QApplication([])
    initial=(172.1234,42.5678,42.1111)
    d=ColourPanel(initial,Mode.HDR,160)
    assert d.selected_colour==initial
    assert len(d.palette_buttons)==8
    d.palette_buttons[2].click()
    assert d.hex_edit.text()=="#E80808"
    anchor=d.model.anchor.copy()
    maximum = max_lightness(Mode.HDR, 160)
    chroma = np.linalg.norm(anchor[1:])
    for position, reduced in ((500, True), (4000, False), (6000, False),
                              (9500, True), (10000, True), (6000, False)):
        d.brightness_slider.setValue(position)
        rgb = decode_colour(d.selected_colour, Mode.HDR, 160)
        actual = xyz_to_jzazbz(rgb @ d.model.matrix.T)
        assert actual[0] == pytest.approx(position / 10000 * maximum, abs=2e-10)
        assert d.brightness_slider.value() == position
        assert d.level_label.text() == f"{rgb.max():,.2f} nits"
        assert d.model.gamut_reduced == reduced
        retained = np.linalg.norm(actual[1:]) / chroma
        if reduced:
            assert retained < 1
            np.testing.assert_allclose(actual[1:], retained * anchor[1:], atol=2e-10, rtol=0)
            assert min(rgb.min(), 10000 - rgb.max()) < 1e-6
        else:
            np.testing.assert_allclose(actual[1:], anchor[1:], atol=2e-10, rtol=0)
    d.hex_edit.setText('#199CF4');d.hex_edited()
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
    maximum = max_lightness(Mode.HDR, 80)
    chroma = np.linalg.norm(choice.anchor[1:])
    for position in np.linspace(0,1,101):
        jz = position * maximum
        choice.set_lightness(jz)
        assert np.isfinite(choice.codes).all()
        assert np.all(np.asarray(choice.codes)>=0) and np.all(np.asarray(choice.codes)<=255)
        rgb = decode_colour(choice.codes, Mode.HDR, 80)
        assert rgb.max() <= 10000 + 1e-7
        actual = xyz_to_jzazbz(rgb @ choice.matrix.T)
        assert actual[0] == pytest.approx(jz, abs=2e-10)
        retained = np.linalg.norm(actual[1:]) / chroma
        np.testing.assert_allclose(actual[1:], retained * choice.anchor[1:], atol=2e-9, rtol=0)
        if choice.gamut_reduced:
            assert retained < 1
            assert min(rgb.min(), 10000 - rgb.max()) < 1e-6
        else:
            assert retained == pytest.approx(1, abs=2e-9)

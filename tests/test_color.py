import numpy as np
import pytest

from ty_screenshot.color import (Mode, TO_2020, TO_709, capture_to_edit,
    edit_to_display, pq_encode_nits, pq_decode_nits, srgb_decode, srgb_encode,
    white_nits, quantize)
from ty_screenshot.document import Document


def test_sdr_white_is_normalized_and_display_white_is_independent():
    # raw Windows value 2000 means 160 nits, or scRGB 2.0.
    assert white_nits(2000) == 160
    actual = capture_to_edit(np.array([[0, 1, 2],[-1,3,2]]), Mode.SDR, 160)
    np.testing.assert_allclose(actual, [[0,.73535698,1],[0,1,1]], atol=1e-6)
    displayed = edit_to_display(actual, Mode.SDR, 240)
    np.testing.assert_allclose(displayed, [[0,1.5,3],[0,3,3]], atol=2e-6)


def test_sdr_white_map_across_monitors():
    rgb = np.array([[[1,1,1],[2,2,2]]],np.float32)
    whites = np.array([[80,160]],np.float32)
    np.testing.assert_allclose(capture_to_edit(rgb,Mode.SDR,whites),1,atol=1e-6)


def test_pq_reference_luminances_and_units():
    # Independent published ST2084 reference values, not a roundtrip-only test.
    nits = np.array([100,203,1000,10000],np.float32)
    expected = [.5080784215,.5806888810,.7518270962,1.0]
    np.testing.assert_allclose(pq_encode_nits(nits),expected,atol=8e-6)
    np.testing.assert_allclose(pq_decode_nits(expected),nits,rtol=7e-5,atol=.005)
    white100 = capture_to_edit(np.ones((1,1,3),np.float32)*1.25,Mode.HDR)
    np.testing.assert_allclose(white100,.5080784215,atol=8e-6)


def test_wide_gamut_negative_scrgb_is_not_clipped_before_matrix():
    # BT.2020 red requires negative G/B in scRGB; retaining it is essential.
    scrgb_red = np.array([1,0,0],np.float32) @ TO_709.T * (1000/80)
    assert scrgb_red[1] < 0 and scrgb_red[2] < 0
    encoded = capture_to_edit(scrgb_red,Mode.HDR)
    decoded = pq_decode_nits(encoded)
    np.testing.assert_allclose(decoded,[1000,0,0],atol=.12)
    np.testing.assert_allclose(TO_2020.sum(1),1,atol=1e-6)


def test_hdr_roundtrip_and_no_sdr_white_scaling():
    rng = np.random.default_rng(3)
    source = rng.random((30,20,3),dtype=np.float32)*12.5
    encoded = capture_to_edit(source,Mode.HDR,80)
    np.testing.assert_array_equal(encoded,capture_to_edit(source,Mode.HDR,480))
    np.testing.assert_allclose(edit_to_display(encoded,Mode.HDR,80),source,rtol=.002,atol=.004)
    np.testing.assert_array_equal(edit_to_display(encoded,Mode.HDR,80),edit_to_display(encoded,Mode.HDR,480))


def test_srgb_piecewise_and_all_8bit_codes():
    np.testing.assert_allclose(srgb_encode([0,.0031308,1]),[0,.040449936,1],atol=1e-7)
    codes = np.arange(256)/255
    np.testing.assert_array_equal(quantize(srgb_encode(srgb_decode(codes)),8),np.arange(256,dtype=np.uint8))


def test_mode_switch_never_destroys_hdr_original():
    original = np.array([[[12.5,-.2,2]]],np.float32)
    doc = Document(original,160)
    for _ in range(10):
        doc.change_mode(Mode.HDR)
        doc.base()
        doc.change_mode(Mode.SDR)
        doc.base()
    np.testing.assert_array_equal(doc.original,original)
    assert not doc.original.flags.writeable


@pytest.mark.parametrize("value",[np.nan,np.inf,-np.inf])
def test_reject_nonfinite(value):
    with pytest.raises(ValueError):
        capture_to_edit([value,1,1],Mode.HDR)

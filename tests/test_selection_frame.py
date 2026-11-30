import numpy as np
from ty_screenshot.selection_frame import SelectionFrame
from ty_screenshot.theme import ACCENT_LINEAR


def test_cached_display_preserves_hdr_original_and_reuses_storage():
    original=np.full((180,300,3),.125,np.float32)
    original[30,40]=[12.5,-.25,.5]
    original.flags.writeable=False
    renderer=SelectionFrame(original)
    frame=renderer.compose([10,10,120,90],[40,30],True,[(10,10)])
    assert frame.dtype==np.float16 and frame.flags.c_contiguous
    np.testing.assert_array_equal(frame[30,40,:3],original[30,40])
    np.testing.assert_array_equal(frame[170,290,:3],np.asarray(original[170,290]*.3,np.float16))
    np.testing.assert_array_equal(frame[10,10],np.array([*ACCENT_LINEAR,1],np.float16))
    second=renderer.compose([150,100,280,170],[200,120],True)
    assert second is frame
    # Old selection decorations are removed, without modifying captured data.
    np.testing.assert_array_equal(second[30,40,:3],np.asarray(original[30,40]*.3,np.float16))
    np.testing.assert_array_equal(original[30,40],[12.5,-.25,.5])
    assert np.all(second[...,3]==1)


def test_magnifier_uses_original_nearest_neighbour_pixels_and_does_not_trail():
    original=np.zeros((240,300,3),np.float32)
    original[32,30]=[20.75,-1.55,-.23]
    renderer=SelectionFrame(original)
    frame=renderer.compose(None,[40,40],False)
    # 24x24 source patch begins at (28,28), enlarged 6x at screen (72,72).
    expected=np.asarray(original[32,30],np.float16)
    np.testing.assert_array_equal(frame[96:102,84:90,:3],np.broadcast_to(expected,(6,6,3)))
    renderer.compose(None,[250,200],False)
    np.testing.assert_array_equal(frame[98,86,:3],np.asarray(original[98,86]*.3,np.float16))


def test_reticle_leaves_every_sampled_pixel_subpixel_uncovered():
    from ty_screenshot.magnifier import draw_reticle, magnified_patch

    source = np.arange(9*9*3,dtype=np.float32).reshape(9,9,3)
    marker = np.array([-1,-1,-1],np.float32)
    for x,y in ((4,4),(0,0),(8,8)):
        patch,left,top = magnified_patch(source,x,y,radius=3,scale=6)
        draw_reticle(patch,left,top,6,marker)
        expected = np.broadcast_to(source[y,x],(6,6,3))
        np.testing.assert_array_equal(patch[top:top+6,left:left+6],expected)
        assert np.any(np.all(patch==marker,axis=2))

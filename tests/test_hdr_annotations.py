"""Regression: actual annotated image pixels, not just an HDR container tag."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import shutil
import struct
import subprocess
import zlib
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from ty_screenshot.color import Mode,pq_decode_nits,quantize
from ty_screenshot.document import Annotation,Document
from ty_screenshot.export import save_image,codec_tool
from ty_screenshot.raster import render


@pytest.fixture(scope="module",autouse=True)
def qt():
    app=QApplication.instance() or QApplication([])
    yield app


def read_png(path):
    data=path.read_bytes();offset=8;chunks={}
    while offset<len(data):
        n=struct.unpack_from(">I",data,offset)[0]
        k=data[offset+4:offset+8]
        chunks[k]=chunks.get(k,b"")+data[offset+8:offset+8+n]
        offset+=n+12
    w,h,depth,color_type,*_=struct.unpack(">IIBBBBB",chunks[b"IHDR"])
    assert depth == 16 and color_type in (2,6)
    channels = 4 if color_type == 6 else 3
    raw=np.frombuffer(zlib.decompress(chunks[b"IDAT"]),np.uint8).reshape(h,w*channels*2+1)
    assert np.all(raw[:,0]==0)
    return raw[:,1:].copy().view(">u2").reshape(h,w,channels)


@pytest.mark.parametrize("kind",["arrow","text","rectangle","step","callout"])
@pytest.mark.parametrize("suffix",[".png",".avif"])
def test_hdr_annotation_values_survive_export(tmp_path,kind,suffix):
    ffmpeg=shutil.which("ffmpeg")
    if suffix==".avif" and (not ffmpeg or not codec_tool("avifenc")):
        pytest.skip("AVIF integration requires libavif and FFmpeg")
    doc=Document(np.zeros((96,192,3)),80,Mode.HDR)
    doc.add(Annotation(kind,(36,36),(165,70),(220,220,220),width=7,
                       text="HDR Text",font_size=32))
    encoded=render(doc)
    opaque=np.all(np.abs(encoded-220/255)<1e-6,axis=-1)
    assert np.count_nonzero(opaque)>10
    expected_nits=float(pq_decode_nits([220/255])[0])
    assert expected_nits>1000
    path=tmp_path/f"{kind}{suffix}"
    save_image(path,encoded,doc.mode)
    if suffix==".png":
        q=read_png(path)
        np.testing.assert_array_equal(q,quantize(encoded,16))
        actual=q.astype(np.float32)/65535
    else:
        result=subprocess.run([ffmpeg,"-v","error","-i",str(path),"-f","rawvideo",
            "-pix_fmt","gbrp10le","-"],capture_output=True,check=True)
        planes=np.frombuffer(result.stdout,"<u2").reshape(3,96,192)
        q=np.stack((planes[2],planes[0],planes[1]),axis=-1)
        np.testing.assert_array_equal(q,quantize(encoded,10))
        actual=q.astype(np.float32)/1023
    restored=pq_decode_nits(actual[opaque])
    np.testing.assert_allclose(restored,expected_nits,rtol=.006)


@pytest.mark.parametrize("suffix", [".png", ".avif"])
def test_hdr_overflow_exports_rgb_and_alpha(tmp_path, suffix):
    doc = Document(np.ones((30,40,3), np.float32), mode=Mode.HDR)
    doc.add(Annotation("rectangle",(-8.25,-5.5),(20,39),(230,140,100),width=3))
    encoded = render(doc)
    assert encoded.shape[2] == 4
    path = tmp_path / f"overflow{suffix}"
    if suffix == ".png":
        save_image(path, encoded, doc.mode)
        np.testing.assert_array_equal(read_png(path), quantize(encoded, 16))
        return
    decoder, ffmpeg = codec_tool("avifdec"), shutil.which("ffmpeg")
    if not decoder or not ffmpeg or not codec_tool("avifenc"):
        pytest.skip("AVIF integration requires libavif and FFmpeg")
    save_image(path, encoded, doc.mode)
    decoded = path.with_suffix(".png")
    subprocess.run([decoder, "--depth", "16", str(path), str(decoded)], capture_output=True, check=True)
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(decoded), "-f", "rawvideo",
                          "-pix_fmt", "rgba64le", "-"], capture_output=True, check=True)
    pixels = np.frombuffer(raw.stdout, "<u2").reshape(encoded.shape)
    np.testing.assert_array_equal(quantize(pixels.astype(np.float32)/65535, 10), quantize(encoded, 10))

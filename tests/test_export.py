from pathlib import Path
import shutil
import struct
import subprocess
import zlib

import numpy as np
import pytest

from ty_screenshot.color import Mode, quantize, pq_decode_nits
from ty_screenshot.export import codec_tool, png_bytes, save_image, content_light_levels


def chunks(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    result = {}
    while pos < len(data):
        length = struct.unpack_from(">I",data,pos)[0]
        kind = data[pos+4:pos+8]
        payload = data[pos+8:pos+8+length]
        crc = struct.unpack_from(">I",data,pos+8+length)[0]
        assert crc == zlib.crc32(kind+payload)
        result[kind] = payload
        pos += length+12
    return result


@pytest.mark.parametrize("mode,cicp",[(Mode.SDR,(1,13,0,1)),(Mode.HDR,(9,16,0,1))])
def test_png_16bit_exact_values_and_metadata(mode,cicp):
    expected = np.arange(65536,dtype=np.uint16).reshape(128,512)
    image = np.repeat((expected.astype(np.float32)/65535)[...,None],3,axis=2)
    parsed = chunks(png_bytes(image,mode))
    assert struct.unpack(">IIBBBBB",parsed[b"IHDR"]) == (512,128,16,2,0,0,0)
    assert parsed[b"cICP"] == bytes(cicp)
    if mode == Mode.HDR:
        peak, average = struct.unpack(">II",parsed[b"cLLI"])
        assert peak == 100000000
        # Independent float32 color decoder cross-check over the full PQ ramp.
        expected_average = float(pq_decode_nits(image)[...,0].mean(dtype=np.float64))
        assert average / 10000 == pytest.approx(expected_average, rel=1e-4)
    else:
        assert b"cLLI" not in parsed
    scanlines = np.frombuffer(zlib.decompress(parsed[b"IDAT"]),np.uint8).reshape(128,512*6+1)
    assert np.all(scanlines[:,0] == 0)
    decoded = scanlines[:,1:].copy().view(">u2").reshape(128,512,3)
    np.testing.assert_array_equal(decoded[...,0],expected)


@pytest.mark.parametrize("mode,prim,trc",[(Mode.SDR,1,13),(Mode.HDR,9,16)])
def test_avif_is_exact_10bit_rgb_and_signals_metadata(tmp_path,mode,prim,trc):
    ffmpeg = shutil.which("ffmpeg")
    if not codec_tool("avifenc") or not ffmpeg:
        pytest.skip("Integration test requires official libavif tools and ffmpeg")
    rng = np.random.default_rng(17)
    q10 = rng.integers(0,1024,(32,64,3),dtype=np.uint16)
    q10[0,:4] = [[0,0,0],[1023,1023,1023],[1023,0,0],[0,1023,0]]
    output = tmp_path / "カラー.avif"
    save_image(output,q10.astype(np.float32)/1023,mode)
    data = output.read_bytes()
    pos = data.index(b"nclx")
    assert data[pos+4:pos+11] == struct.pack(">HHHB",prim,trc,0,128)
    if mode == Mode.HDR:
        pos = data.index(b"clli")
        peak, average = struct.unpack(">HH",data[pos+4:pos+8])
        assert peak == 10000
        # Decode the saved 10-bit RGB, then independently weight BT.2020 Y.
        linear = pq_decode_nits(q10.astype(np.float32)/1023)
        expected_average = (linear @ np.array([.262700212, .677998072, .059301716])).mean()
        assert average == pytest.approx(expected_average, abs=.6)
    else:
        assert b"clli" not in data
    decoded = subprocess.run([ffmpeg,"-v","error","-i",str(output),"-f","rawvideo",
        "-pix_fmt","gbrp10le","-"],capture_output=True,check=True).stdout
    planes = np.frombuffer(decoded,"<u2").reshape(3,32,64)
    rgb = np.stack([planes[2],planes[0],planes[1]],axis=-1)
    np.testing.assert_array_equal(rgb,q10)


@pytest.mark.parametrize("depth", [10,16])
def test_content_light_levels_black_white_and_saturated_red(depth):
    maximum = (1 << depth) - 1
    assert content_light_levels(np.zeros((1,1,3),np.uint16),depth) == (0,0)
    # Cross the row-batch boundary; mean Y must include the whole image.
    rgb = np.zeros((258,2,3),np.uint16)
    rgb[::2,0] = maximum
    rgb[::2,1,0] = maximum
    peak, average = content_light_levels(rgb,depth)
    assert peak == pytest.approx(10000,abs=1e-8)
    assert average == pytest.approx(10000 * (1 + .262700212011267) / 4,abs=1e-7)


def test_png_metadata_uses_quantized_pixels_and_preserves_hdr_peak():
    parsed = chunks(png_bytes(np.full((2,3,3),.5),Mode.HDR))
    # 0.5 rounds to code 32768; this is its PQ luminance, not that of float 0.5.
    assert struct.unpack(">II",parsed[b"cLLI"]) == (922528,922528)


def test_failed_export_preserves_existing_file(tmp_path,monkeypatch):
    path = tmp_path/"existing.avif"
    path.write_bytes(b"original")
    monkeypatch.setattr("ty_screenshot.export.codec_tool",lambda _:None)
    with pytest.raises(RuntimeError):
        save_image(path,np.zeros((2,2,3)),Mode.HDR)
    assert path.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [path]

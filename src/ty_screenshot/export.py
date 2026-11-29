"""16-bit lossless PNG and 10-bit identity-matrix lossless AVIF exports."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

import numpy as np

from .color import Mode, quantize, REC2020_XYZ, M1, M2, C1, C2, C3


def content_light_levels(rgb, depth):
    """MaxCLL (max RGB) and MaxFALL (mean Y), in nits, from saved PQ codes.

    Use float64 for metadata precision and bounded row batches for large captures.
    A still image has one frame, so its mean luminance is its MaxFALL.
    """
    maximum = (1 << depth) - 1

    def decode(codes):
        p = (np.asarray(codes, dtype=np.float64) / maximum) ** (1 / M2)
        return 10000 * (np.maximum(p - C1, 0) / (C2 - C3 * p)) ** (1 / M1)

    peak = float(decode(rgb.max()))
    total = 0.0
    for start in range(0, rgb.shape[0], 256):
        linear = decode(rgb[start:start + 256])
        total += float(np.sum(linear @ REC2020_XYZ[1], dtype=np.float64))
    return peak, total / (rgb.shape[0] * rgb.shape[1])


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind+data))


def png_bytes(encoded, mode):
    pixels = quantize(encoded, 16)
    h, w, channels = pixels.shape
    if channels not in (3, 4) or w < 1 or h < 1:
        raise ValueError("RGBまたはRGBA画像が必要です。")
    # No 10-bit truncation: PNG stores all 16 bits.
    raw = pixels.astype(">u2").tobytes()
    stride = w * channels * 2
    rows = b"".join(b"\0" + raw[y*stride:(y+1)*stride] for y in range(h))
    primaries, transfer = (1, 13) if mode == Mode.SDR else (9, 16)
    light_metadata = b""
    if mode == Mode.HDR:
        levels = content_light_levels(pixels[..., :3], 16)
        light_metadata = _chunk(b"cLLI", struct.pack(">II", *(round(nits * 10000) for nits in levels)))
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 6 if channels == 4 else 2, 0, 0, 0))
            + _chunk(b"cICP", bytes((primaries, transfer, 0, 1)))
            + light_metadata
            + _chunk(b"IDAT", zlib.compress(rows, 6)) + _chunk(b"IEND", b""))


def codec_tool(name):
    roots = [Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])),
             Path(sys.executable).parent]
    for root in roots:
        for candidate in (root / "tools" / "vendor" / f"{name}.exe", root / f"{name}.exe"):
            if candidate.is_file():
                return str(candidate)
    return shutil.which(name)


def save_image(path, encoded, mode):
    path = Path(path)
    extension = path.suffix.lower()
    if extension not in (".png", ".avif"):
        raise ValueError("PNG または AVIF を選択してください。")
    # Atomic replacement: a failed codec invocation must not destroy an existing file.
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix=".ty-", suffix=extension, dir=path.parent)
    os.close(fd)
    try:
        if extension == ".png":
            Path(staging).write_bytes(png_bytes(encoded, mode))
        else:
            tool = codec_tool("avifenc")
            if not tool:
                raise RuntimeError("avifenc.exe が見つかりません。tools/setup_codecs.py を実行してください。")
            with tempfile.TemporaryDirectory(prefix="ty-avif-") as tmp:
                source = Path(tmp) / "input.png"
                # Quantize once, then scale the full 0..1023 interval to 0..65535.
                # libavif normalizes by the full input maximum, not a bit shift.
                q10 = quantize(encoded, 10)
                input16 = q10.astype(np.float32) / 1023
                source.write_bytes(png_bytes(input16, mode))
                cicp = "1/13/0" if mode == Mode.SDR else "9/16/0"
                # AVIF stores whole nits; derive them from the final 10-bit codes,
                # rather than from the 16-bit PNG used to feed the encoder.
                light_options = []
                if mode == Mode.HDR:
                    levels = content_light_levels(q10[..., :3], 10)
                    light_options = ["--clli", ",".join(str(round(n)) for n in levels)]
                command = [tool, "--lossless", "--depth", "10", "--yuv", "444",
                           "--range", "full", "--cicp", cicp, *light_options,
                           "--codec", "aom", "--speed", "8", "--jobs", "4",
                           str(source), staging]
                result = subprocess.run(command, capture_output=True, timeout=180,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if result.returncode:
                    raise RuntimeError(result.stderr.decode("utf-8", "replace")[-2000:])
        os.replace(staging, path)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)

"""Compare source and compiled color diagnostic exports, including AVIF pixels."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zlib

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from ty_screenshot.export import content_light_levels


def png_pixels_and_metadata(path):
    data=path.read_bytes()
    assert data[:8]==b"\x89PNG\r\n\x1a\n"
    chunks={}
    offset=8
    while offset<len(data):
        length=struct.unpack_from(">I",data,offset)[0]
        kind=data[offset+4:offset+8]
        payload=data[offset+8:offset+8+length]
        crc=struct.unpack_from(">I",data,offset+8+length)[0]
        assert crc==zlib.crc32(kind+payload)
        chunks[kind]=chunks.get(kind,b"")+payload
        offset+=length+12
    w,h,depth,color,*_=struct.unpack(">IIBBBBB",chunks[b"IHDR"])
    assert (depth,color)==(16,2)
    rows=np.frombuffer(zlib.decompress(chunks[b"IDAT"]),np.uint8).reshape(h,w*6+1)
    assert np.all(rows[:,0]==0)
    return rows[:,1:].copy().view(">u2").reshape(h,w,3),chunks


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("native",type=Path)
    args=parser.parse_args()
    ffmpeg=shutil.which("ffmpeg")
    if not ffmpeg: raise RuntimeError("FFmpeg is required for independent AVIF decoding")
    report={}
    for mode,p,t in (("SDR",1,13),("HDR",9,16)):
        name=f"capture-verified-{mode}"
        source_png=args.source/f"{name}.png"
        native_png=args.native/f"{name}.png"
        pixels,metadata=png_pixels_and_metadata(native_png)
        assert native_png.read_bytes()==source_png.read_bytes(),f"{mode}: PNG differs"
        assert metadata[b"cICP"]==bytes((p,t,0,1))
        if mode=="HDR":
            assert struct.unpack(">II",metadata[b"cLLI"])==tuple(
                round(n*10000) for n in content_light_levels(pixels,16))
        else:
            assert b"cLLI" not in metadata
        # The 16-bit PNG is an independently readable reference for the float
        # render. The original 10-bit decision differs from this by at most 1 LSB
        # at a half-step; exact source/native AVIF equality is checked separately.
        decoded=[]
        for folder in (args.source,args.native):
            path=folder/f"{name}.avif"
            data=path.read_bytes()
            index=data.index(b"nclx")
            assert data[index+4:index+11]==struct.pack(">HHHB",p,t,0,128)
            result=subprocess.run([ffmpeg,"-v","error","-i",str(path),"-f","rawvideo",
                "-pix_fmt","gbrp10le","-"],capture_output=True,check=True,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            h,w=pixels.shape[:2]
            planes=np.frombuffer(result.stdout,"<u2").reshape(3,h,w)
            decoded.append(np.stack((planes[2],planes[0],planes[1]),axis=-1))
            if mode=="HDR":
                index=data.index(b"clli")
                assert data[index+4:index+8]==struct.pack(">HH",*(
                    round(n) for n in content_light_levels(decoded[-1],10)))
            else:
                assert b"clli" not in data
        np.testing.assert_array_equal(*decoded)
        png_q10=np.rint(pixels.astype(np.float64)*1023/65535).astype(np.int32)
        max_error=int(np.abs(decoded[1].astype(np.int32)-png_q10).max())
        assert max_error<=1
        report[mode]={"png_identical":True,"avif_decoded_10bit_identical":True,
                      "metadata_ok":True,"png16_to_avif10_max_lsb":max_error}
    (args.native/"export-comparison.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))


if __name__=="__main__":
    main()

"""Minimal D3D11 COM calls; all textures and the presentation swapchain are FP16.

No GDI/8-bit screenshot fallback is allowed: it would silently lose HDR values.
"""
import ctypes as C
from ctypes import wintypes as W
import uuid

import numpy as np

P = C.c_void_p
U = C.c_uint32
HRESULT = C.c_int32


class GUID(C.Structure):
    _fields_ = [("data", C.c_ubyte * 16)]

    def __init__(self, value):
        super().__init__()
        self.data[:] = uuid.UUID(value).bytes_le


def check(hr):
    if hr < 0:
        raise OSError(f"Direct3D/WinRT エラー 0x{hr & 0xffffffff:08X}")
    return hr


def invoke(ptr, index, result, args, *values):
    if not ptr:
        raise RuntimeError("COM object is closed")
    vtable = C.cast(ptr, C.POINTER(C.POINTER(P))).contents
    return C.WINFUNCTYPE(result, P, *args)(vtable[index])(ptr, *values)


class Com:
    def __init__(self, ptr):
        self.ptr = ptr if isinstance(ptr, P) else P(ptr)

    def query(self, iid):
        out = P()
        check(invoke(self.ptr, 0, HRESULT, [C.POINTER(GUID), C.POINTER(P)],
                     C.byref(GUID(iid)), C.byref(out)))
        return Com(out)

    def close(self):
        if self.ptr:
            invoke(self.ptr, 2, U, [])
            self.ptr = P()

    def __del__(self):
        self.close()


class Sample(C.Structure):
    _fields_ = [("Count", U), ("Quality", U)]


class TextureDesc(C.Structure):
    _fields_ = [("Width", U), ("Height", U), ("MipLevels", U), ("ArraySize", U),
                ("Format", U), ("SampleDesc", Sample), ("Usage", U),
                ("BindFlags", U), ("CPUAccessFlags", U), ("MiscFlags", U)]


class Mapped(C.Structure):
    _fields_ = [("data", P), ("row_pitch", U), ("depth_pitch", U)]


class SwapDesc(C.Structure):
    _fields_ = [("Width", U), ("Height", U), ("Format", U), ("Stereo", W.BOOL),
                ("SampleDesc", Sample), ("BufferUsage", U), ("BufferCount", U),
                ("Scaling", U), ("SwapEffect", U), ("AlphaMode", U), ("Flags", U)]


TEXTURE_IID = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"
DXGI_DEVICE_IID = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"


class Device:
    def __init__(self):
        dll = C.WinDLL("d3d11")
        create = dll.D3D11CreateDevice
        create.argtypes = [P, U, P, U, P, U, U, C.POINTER(P), C.POINTER(U), C.POINTER(P)]
        create.restype = HRESULT
        device, context, level = P(), P(), U()
        # Hardware-only: do not silently use WARP and claim an accurate HDR display.
        check(create(None, 1, None, 0x20, None, 0, 7,
                     C.byref(device), C.byref(level), C.byref(context)))
        self.device, self.context = Com(device), Com(context)

    def texture(self, width, height, staging=False):
        desc = TextureDesc(width, height, 1, 1, 10, Sample(1, 0),
                           3 if staging else 0, 0, 0x20000 if staging else 0, 0)
        out = P()
        check(invoke(self.device.ptr, 5, HRESULT,
                     [C.POINTER(TextureDesc), P, C.POINTER(P)], C.byref(desc), None, C.byref(out)))
        return Com(out)

    def read_texture(self, texture, width, height):
        desc = TextureDesc()
        invoke(texture,10,None,[C.POINTER(TextureDesc)],C.byref(desc))
        if desc.Format != 10 or width > desc.Width or height > desc.Height:
            raise RuntimeError("キャプチャ中にフレームの形式またはサイズが変わりました。再試行してください。")
        staging = self.texture(desc.Width, desc.Height, True)
        try:
            invoke(self.context.ptr, 47, None, [P, P], staging.ptr, texture)
            mapped = Mapped()
            check(invoke(self.context.ptr, 14, HRESULT,
                         [P, U, U, U, C.POINTER(Mapped)], staging.ptr, 0, 1, 0, C.byref(mapped)))
            try:
                storage = (C.c_ubyte * (mapped.row_pitch * height)).from_address(mapped.data)
                rows = np.frombuffer(storage, np.uint8).reshape(height, mapped.row_pitch)
                rgba = rows[:, :width*8].copy().view(np.float16).reshape(height, width, 4)
                return rgba[..., :3].astype(np.float32)
            finally:
                invoke(self.context.ptr, 15, None, [P, U], staging.ptr, 0)
        finally:
            staging.close()

    def close(self):
        self.context.close()
        self.device.close()


class Presenter:
    def __init__(self, hwnd, width, height):
        self.gpu = Device()
        dll = C.WinDLL("dxgi")
        create = dll.CreateDXGIFactory1
        create.argtypes = [C.POINTER(GUID), C.POINTER(P)]
        create.restype = HRESULT
        ptr = P()
        check(create(C.byref(GUID("50c83a1c-e072-4c48-87b0-3630fa36a6d0")), C.byref(ptr)))
        factory = Com(ptr)
        try:
            desc = SwapDesc(max(1, width), max(1, height), 10, False, Sample(1, 0),
                            0x20, 2, 0, 4, 3, 0)
            out = P()
            check(invoke(factory.ptr, 15, HRESULT,
                         [P, W.HWND, C.POINTER(SwapDesc), P, P, C.POINTER(P)],
                         self.gpu.device.ptr, hwnd, C.byref(desc), None, None, C.byref(out)))
            first = Com(out)
            try:
                self.swap = first.query("94d99bdb-f1f8-4ab0-b236-7da0170edab1")
            finally:
                first.close()
            # Disable DXGI's automatic Alt+Enter fullscreen handling.
            check(invoke(factory.ptr, 8, HRESULT, [W.HWND, U], hwnd, 2))
            supported = U()
            check(invoke(self.swap.ptr, 37, HRESULT, [U, C.POINTER(U)], 1, C.byref(supported)))
            if not supported.value & 1:
                raise RuntimeError("この表示先は scRGB のプレゼンテーションをサポートしていません。")
            check(invoke(self.swap.ptr, 38, HRESULT, [U], 1))  # RGB_FULL_G10_NONE_P709
            self.size = (max(1, width), max(1, height))
        finally:
            factory.close()

    def present(self, rgb):
        height, width = rgb.shape[:2]
        rgba = np.ones((height, width, 4), np.float16)
        rgba[..., :3] = rgb
        self.present_rgba16(rgba)

    def present_rgba16(self, rgba):
        """Upload an already prepared FP16 frame without conversion or copying."""
        if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.float16 or not rgba.flags.c_contiguous:
            raise ValueError("連続したRGBA16Float画像が必要です。")
        height, width = rgba.shape[:2]
        if (width, height) != self.size:
            check(invoke(self.swap.ptr, 13, HRESULT, [U, U, U, U, U], 2, width, height, 10, 0))
            self.size = width, height
        back = P()
        check(invoke(self.swap.ptr, 9, HRESULT, [U, C.POINTER(GUID), C.POINTER(P)],
                     0, C.byref(GUID(TEXTURE_IID)), C.byref(back)))
        buffer = Com(back)
        try:
            invoke(self.gpu.context.ptr, 48, None, [P, U, P, P, U, U],
                   buffer.ptr, 0, None, rgba.ctypes.data, width*8, width*height*8)
            check(invoke(self.swap.ptr, 8, HRESULT, [U, U], 0, 0))
        finally:
            buffer.close()

    def close(self):
        self.swap.close()
        self.gpu.close()

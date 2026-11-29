"""Desktop WinRT interop using the public PyWinRT v4 capsule contract and OS DLLs.

Keeps the small D3D/desktop bridge in reviewable Python instead of additional
compiled interop wheels. PyWinRT owns all projected WinRT objects.
"""
import ctypes as C
from ctypes import wintypes as W
from uuid import UUID

import winrt.runtime.interop as runtime
from winrt.windows.graphics.capture import GraphicsCaptureItem
from winrt.windows.graphics.directx.direct3d11 import IDirect3DDevice

from .d3d import Com, GUID, HRESULT, P, check, invoke, TEXTURE_IID

_capsule_new = C.pythonapi.PyCapsule_New
_capsule_new.argtypes = [P, C.c_char_p, P]
_capsule_new.restype = C.py_object
_CAPSULE_NAME = b"winrt.interface"


def _wrap_owned(ptr, projected_type):
    # wrap_interface copies the interface reference. The temporary capsule borrows
    # our reference, which we release after the projected object has acquired it.
    owned = Com(ptr)
    try:
        capsule = _capsule_new(owned.ptr, _CAPSULE_NAME, None)
        return runtime.wrap_interface(capsule, projected_type)
    finally:
        owned.close()


def capture_item(handle, is_window=False):
    factory = runtime.get_activation_factory(
        GraphicsCaptureItem, UUID("3628e81b-3cac-4c60-b7f4-23ce0e0c3356"))
    ptr = runtime.interface_pointer(factory)
    out = P()
    check(invoke(ptr, 3 if is_window else 4, HRESULT,
                 [W.HANDLE, C.POINTER(GUID), C.POINTER(P)], handle,
                 C.byref(GUID("79c3f95b-31f7-4ec2-a464-632ef5d30760")), C.byref(out)))
    return _wrap_owned(out, GraphicsCaptureItem)


def winrt_device(dxgi_device):
    create = C.WinDLL("d3d11").CreateDirect3D11DeviceFromDXGIDevice
    create.argtypes = [P, C.POINTER(P)]
    create.restype = HRESULT
    out = P()
    check(create(dxgi_device, C.byref(out)))
    return _wrap_owned(out, IDirect3DDevice)


def surface_texture(surface):
    ptr = runtime.interface_pointer(surface)
    access_ptr = P()
    check(invoke(ptr, 0, HRESULT, [C.POINTER(GUID), C.POINTER(P)],
                 C.byref(GUID("a9b3d012-3df2-4ee3-b8d1-8695f457d3c1")), C.byref(access_ptr)))
    access = Com(access_ptr)
    try:
        texture = P()
        check(invoke(access.ptr, 3, HRESULT, [C.POINTER(GUID), C.POINTER(P)],
                     C.byref(GUID(TEXTURE_IID)), C.byref(texture)))
        return Com(texture)
    finally:
        access.close()

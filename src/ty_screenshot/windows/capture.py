"""Windows.Graphics.Capture only, RGBA16Float frame pool, CPU readback without tone mapping."""
import time

from .d3d import Device, DXGI_DEVICE_IID, TEXTURE_IID


def capture(monitor=None, window=None, timeout=3.0):
    import winrt.windows.graphics.capture as wgc
    from winrt.windows.graphics.directx import DirectXPixelFormat
    from .interop import capture_item, winrt_device, surface_texture

    if not wgc.GraphicsCaptureSession.is_supported():
        raise RuntimeError("この環境では Windows.Graphics.Capture を利用できません。")
    item = capture_item(window or monitor, is_window=bool(window))
    gpu = Device()
    dxgi = gpu.device.query(DXGI_DEVICE_IID)
    pool = session = frame = None
    try:
        device = winrt_device(dxgi.ptr)
        pool = wgc.Direct3D11CaptureFramePool.create_free_threaded(
            device, DirectXPixelFormat.R16_G16_B16_A16_FLOAT, 2, item.size)
        session = pool.create_capture_session(item)
        session.is_cursor_capture_enabled = False
        session.start_capture()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = pool.try_get_next_frame()
            if frame is not None:
                texture = surface_texture(frame.surface)
                try:
                    size = frame.content_size
                    return gpu.read_texture(texture.ptr, size.width, size.height)
                finally:
                    texture.close()
            time.sleep(.008)
        raise TimeoutError("キャプチャのフレームを取得できませんでした。")
    finally:
        if frame is not None:
            frame.close()
        if session is not None:
            session.close()
        if pool is not None:
            pool.close()
        dxgi.close()
        gpu.close()

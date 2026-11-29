"""Build the Windows x64 standalone application with Nuitka."""
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

import ziglang

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ty_screenshot import __version__


def main():
    site = Path(sysconfig.get_path("platlib"))
    if not (ROOT / "tools/vendor/avifenc.exe").is_file():
        raise SystemExit("Run tools/setup_codecs.py first.")

    env = os.environ.copy()
    env["NUITKA_CACHE_DIR"] = str(ROOT / "build/nuitka-cache")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(ROOT / "build/zig-global")
    env["ZIG_LOCAL_CACHE_DIR"] = str(ROOT / "build/zig-local")
    env["PATH"] = str(Path(ziglang.__file__).parent) + os.pathsep + env["PATH"]
    env["PYTHONPATH"] = str(ROOT / "src")

    # The editor uses Pillow for resizing and for writing PNG thumbnails.
    exclusions = [
        "tkinter", "pytest", "unittest", "numpy.fft", "numpy.random", "ssl", "_ssl",
        "PIL.ImageQt", "PIL.ImageCms", "PySide6.QtNetwork", "PySide6.QtWebEngine*",
    ]
    exclusions.extend(
        f"PIL.{plugin.stem}"
        for plugin in (site / "PIL").glob("*ImagePlugin.py")
        if plugin.stem != "PngImagePlugin"
    )
    command = [
        sys.executable, "-m", "nuitka", "--mode=standalone", "--zig",
        "--enable-plugin=pyside6", "--noinclude-qt-plugins=imageformats,iconengines,tls,styles",
        "--windows-console-mode=disable", "--file-reference-choice=runtime",
        "--output-dir=build/native", "--output-filename=TY_Screenshot.exe",
        "--product-name=TY Screenshot", f"--product-version={__version__}",
        f"--file-version={__version__}", "--assume-yes-for-downloads", "--update-check=never",
        "--include-package=ty_screenshot", "--include-package=winrt.runtime",
        "--include-package=winrt.system",
        "--include-module=winrt.windows.foundation",
        "--include-module=winrt.windows.foundation.collections",
        "--include-module=winrt.windows.graphics",
        "--include-module=winrt.windows.graphics.capture",
        "--include-module=winrt.windows.graphics.directx",
        "--include-module=winrt.windows.graphics.directx.direct3d11",
        "--nofollow-import-to=" + ",".join(exclusions),
        "--report=build/native-report.xml",
    ]
    table_root = site / "winrt"
    for table in sorted(table_root.rglob("*.pywinrt")):
        destination = "winrt/" + table.relative_to(table_root).as_posix()
        command.append(f"--include-data-files={table}={destination}")

    subprocess.run([*command, "run.py"], cwd=ROOT, env=env, check=True)
    from package import assemble

    assemble()


if __name__ == "__main__":
    main()

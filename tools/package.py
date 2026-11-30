"""Assemble the public binary and its matching Qt source release asset."""
import base64
from fnmatch import fnmatch
import hashlib
from importlib.metadata import distributions, version
import json
from pathlib import Path
import shutil
import ssl
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pefile

from setup_codecs import VENDOR, fetch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ty_screenshot import __version__

QT_VERSION = "6.12.0"
QT_DOWNLOAD = "https://download.qt.io/official_releases"
QT_ARCHIVES = {
    "qtbase-everywhere-src-6.12.0.tar.xz": (
        f"{QT_DOWNLOAD}/qt/6.12/6.12.0/submodules/qtbase-everywhere-src-6.12.0.tar.xz",
        "a951bd163c7b80fc6b8c88d7668fb56abf91c152373e13c10666763238131307",
    ),
    "pyside-setup-everywhere-src-6.12.0.tar.xz": (
        f"{QT_DOWNLOAD}/QtForPython/pyside6/PySide6-6.12.0-src/pyside-setup-everywhere-src-6.12.0.tar.xz",
        "099c1a597cf33c1b000e11cf68a0b82d216fb802bf81726efc720394f10c7751",
    ),
}
AVIF_NOTICES = {
    "libavif-LICENSE": "https://raw.githubusercontent.com/AOMediaCodec/libavif/v1.4.1/LICENSE",
    "libaom-LICENSE": "https://aomedia.googlesource.com/aom/+/v3.13.2/LICENSE?format=TEXT",
    "libaom-PATENTS": "https://aomedia.googlesource.com/aom/+/v3.13.2/PATENTS?format=TEXT",
    "dav1d-COPYING": "https://raw.githubusercontent.com/videolan/dav1d/1.5.3/COPYING",
    "libsharpyuv-LICENSE": "https://raw.githubusercontent.com/webmproject/libwebp/v1.6.0/COPYING",
    "libsharpyuv-PATENTS": "https://raw.githubusercontent.com/webmproject/libwebp/v1.6.0/PATENTS",
    "libpng-LICENSE": "https://raw.githubusercontent.com/pnggroup/libpng/v1.6.55/LICENSE",
    "zlib-LICENSE": "https://raw.githubusercontent.com/madler/zlib/v1.3.2/LICENSE",
    "libjpeg-turbo-LICENSE.md": "https://raw.githubusercontent.com/libjpeg-turbo/libjpeg-turbo/3.1.3/LICENSE.md",
    "libjpeg-turbo-README.ijg": "https://raw.githubusercontent.com/libjpeg-turbo/libjpeg-turbo/3.1.3/README.ijg",
}
DIST_LICENSES = {"nuitka", "numpy", "pillow", "typing_extensions"}
RELEASE_DOCS = ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "AGENTS.md", "skills-lock.json")
PUBLIC_FILES = (*RELEASE_DOCS, ".gitignore", ".python-version", "pyproject.toml", "uv.lock", "run.py")
PUBLIC_DOCS = ("BUILD.md", "manual.html", "manual-assets/editor-hdr.png")
RELEASE_NAME = f"TY_Screenshot_{__version__}"
QT_SOURCE_NAME = f"{RELEASE_NAME}_Qt_sources.zip"


def copy_file(path, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def qt_sources():
    if any(version(name) != QT_VERSION for name in ("PySide6-Essentials", "shiboken6")):
        raise RuntimeError("Update the corresponding Qt source archives for this Qt build.")
    cache = ROOT / "build/qt-sources"
    cache.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in QT_ARCHIVES.items():
        path = cache / name
        if not path.exists() or sha256(path) != digest:
            data = fetch(url)
            if hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError(f"Qt source archive SHA-256 mismatch: {name}")
            path.write_bytes(data)
        yield path


def copy_qt_notices(archives, destination):
    for archive in archives:
        component = "qtbase" if archive.name.startswith("qtbase-") else "pyside-setup"
        index = {}
        with tarfile.open(archive, mode="r|xz") as source:
            for item in source:
                parts = Path(item.name).parts
                if not item.isfile() or len(parts) < 3 or ".." in parts:
                    continue
                _, section, *relative = parts
                name = relative[-1].lower()
                license_text = section == "LICENSES" and name != "licenseref-qt-commercial.txt"
                attribution = section in ("src", "sources") and (
                    name == "qt_attribution.json"
                    or name.startswith(("license", "copying", "notice", "copyright", "patents"))
                )
                if not (license_text or attribution):
                    continue
                # Keep ZIP member paths short enough for Windows extraction.
                if license_text:
                    target = destination / component / "LICENSES" / relative[-1]
                else:
                    name = f"{len(index) + 1:03d}-{relative[-1]}"
                    index[name] = item.name
                    target = destination / component / "attributions" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(item) as stream, target.open("wb") as output:
                    shutil.copyfileobj(stream, output)
        manifest = destination / component / "attributions" / "source-paths.json"
        manifest.write_text(json.dumps(index, indent=2), encoding="utf-8")


def copy_wheel_notices(destination):
    for dist in distributions():
        name = dist.metadata["Name"].lower().replace("-", "_")
        if name not in DIST_LICENSES and not name.startswith("winrt_"):
            continue
        for file in dist.files or ():
            if len(file.parts) > 2 and file.parts[1] == "licenses":
                component = file.parts[0].removesuffix(".dist-info")
                copy_file(dist.locate_file(file), destination.joinpath(component, *file.parts[2:]))


def download_notice(url, path):
    cached = ROOT / "build/notices" / path.parent.name / path.name
    if not cached.is_file():
        data = fetch(url)
        if url.endswith("?format=TEXT"):
            data = base64.b64decode(data)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
    copy_file(cached, path)


def copy_notices(built, destination, archives):
    copy_wheel_notices(destination)
    copy_qt_notices(archives, destination / "Qt")
    copy_file(Path(sys.base_prefix) / "LICENSE.txt", destination / "CPython/LICENSE.txt")
    if (built / "_lzma.pyd").exists():
        download_notice("https://raw.githubusercontent.com/tukaani-project/xz/v5.2.5/COPYING",
                        destination / "CPython/xz-COPYING")
    if (built / "libcrypto-3.dll").exists():
        openssl = ssl.OPENSSL_VERSION.split()[1]
        upstream = f"https://raw.githubusercontent.com/openssl/openssl/openssl-{openssl}"
        download_notice(f"{upstream}/LICENSE.txt", destination / f"OpenSSL-{openssl}/LICENSE.txt")
    for name, url in AVIF_NOTICES.items():
        download_notice(url, destination / "libavif" / name)
    copy_file(VENDOR / "source.json", destination / "libavif/source.json")


def use_system_vc_runtime(root):
    # NumPy's wheel imports a renamed copy of the Windows C++ runtime.
    # Redirect the unsigned extension to the official, separately installed runtime.
    aliases = {p.name.lower() for p in root.rglob("msvcp140-*.dll")}
    redirected = set()
    for path in root.rglob("*.pyd"):
        if path.name.lower() != "_multiarray_umath.pyd":
            continue
        with pefile.PE(str(path)) as image:
            for entry in image.DIRECTORY_ENTRY_IMPORT:
                name = entry.dll.decode("ascii").lower()
                if name not in aliases:
                    continue
                security = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]
                if image.OPTIONAL_HEADER.DATA_DIRECTORY[security].Size:
                    raise RuntimeError(f"Refusing to modify a signed dependency: {path.name}")
                offset = image.get_offset_from_rva(entry.struct.Name)
                replacement = b"msvcp140.dll".ljust(len(entry.dll), b"\0")
                if not image.set_bytes_at_offset(offset, replacement):
                    raise RuntimeError(f"Could not update the runtime import: {path.name}")
                image.write(str(path))
                redirected.add(name)
    if aliases != redirected:
        raise RuntimeError("Unexpected NumPy runtime imports. Review the wheel before packaging.")
    for path in root.rglob("*.dll"):
        if any(fnmatch(path.name.lower(), pattern) for pattern in ("msvcp140*.dll", "vcruntime140*.dll")):
            path.unlink()


def copy_public_source(destination):
    for name in PUBLIC_FILES:
        copy_file(ROOT / name, destination / name)
    for name in PUBLIC_DOCS:
        copy_file(ROOT / "documents" / name, destination / "documents" / name)
    for folder in ("src", "tests", "tools"):
        for path in (ROOT / folder).rglob("*.py"):
            relative = path.relative_to(ROOT)
            if "vendor" not in relative.parts and "__pycache__" not in relative.parts:
                copy_file(path, destination / relative)


def write_zip(source, output):
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source.parent).as_posix())


def assemble():
    built = ROOT / "build/native/run.dist"
    if not (built / "TY_Screenshot.exe").is_file():
        raise RuntimeError("Run tools/build.py first.")
    archives = list(qt_sources())
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    zip_name = f"{RELEASE_NAME}_Windows_x64.zip"
    with TemporaryDirectory(dir=dist) as temporary:
        staging = Path(temporary)
        binary = staging / RELEASE_NAME
        shutil.copytree(built, binary)
        plugins = binary / "PySide6/qt-plugins/platforms"
        if not (plugins / "qwindows.dll").is_file():
            raise RuntimeError("The Windows Qt platform plugin is missing.")
        for plugin in plugins.glob("*.dll"):
            if plugin.name != "qwindows.dll":
                plugin.unlink()
        use_system_vc_runtime(binary)
        copy_file(VENDOR / "avifenc.exe", binary / "avifenc.exe")
        for name in RELEASE_DOCS:
            copy_file(ROOT / name, binary / name)
        for name in PUBLIC_DOCS:
            copy_file(ROOT / "documents" / name, binary / "documents" / name)
        copy_public_source(binary / "source")
        copy_notices(built, binary / "THIRD_PARTY_LICENSES", archives)
        write_zip(binary, staging / zip_name)
        with ZipFile(staging / QT_SOURCE_NAME, "w", ZIP_STORED) as archive:
            for path in archives:
                archive.write(path, path.name)
        for name in (QT_SOURCE_NAME, zip_name):
            output = dist / name
            (staging / name).replace(output)
            print(f"{name} ({output.stat().st_size / 1048576:.1f} MiB)  SHA256 {sha256(output)}")
    return dist / zip_name


if __name__ == "__main__":
    assemble()

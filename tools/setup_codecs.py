"""Install the hash-pinned libavif tools used by the application and tests."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

VERSION = "v1.4.1"
URL = f"https://github.com/AOMediaCodec/libavif/releases/download/{VERSION}/windows-artifacts.zip"
SHA256 = "54d665ba6ca8f4ba98fa3dc2c761ebe78c32fadf93d3bf92d5880a6622271656"
VENDOR = Path(__file__).resolve().parent / "vendor"


def fetch(url):
    return subprocess.check_output([
        "curl.exe", "--fail", "--silent", "--show-error", "--location",
        "--connect-timeout", "10", "--max-time", "120", "--retry", "2", url,
    ])


def main():
    data = fetch(URL)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RuntimeError("libavif release archive SHA-256 mismatch.")
    VENDOR.mkdir(parents=True, exist_ok=True)
    with ZipFile(io.BytesIO(data)) as archive:
        for executable in ("avifenc.exe", "avifdec.exe"):
            member, = (item for item in archive.namelist() if Path(item).name == executable)
            (VENDOR / executable).write_bytes(archive.read(member))
    (VENDOR / "source.json").write_text(
        json.dumps({"version": VERSION, "url": URL, "sha256": SHA256}, indent=2),
        encoding="utf-8",
    )
    print(f"Installed libavif {VERSION} into tools/vendor.")


if __name__ == "__main__":
    main()

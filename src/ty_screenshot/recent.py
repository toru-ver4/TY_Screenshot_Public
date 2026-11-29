"""Local capture projects with a lossless original and a replaceable latest edit."""
from dataclasses import asdict, dataclass
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image
from PySide6.QtCore import QStandardPaths

from .clipboard import composite_srgb
from .color import Mode, quantize
from .document import Annotation, Document


SUFFIX = ".tycapture"
CAPACITY_NOTICE = 2_000_000_000
_archive_lock = Lock()


def recent_folder():
    downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return (Path(downloads) if downloads else Path.home() / "Downloads") / "TY Screenshot" / "Recent"


def new_project_path(folder):
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
    return folder / f"{stamp}_{uuid4().hex[:12]}{SUFFIX}"


def edit_state(doc):
    return json.dumps({
        "version": 1,
        "mode": doc.mode,
        "border": doc.border,
        "border_color": doc.border_color,
        "annotations": [asdict(item) for item in doc.annotations],
        "exported": not doc.dirty,
    },ensure_ascii=False,allow_nan=False)


def write_project(path, doc, state, *, reuse_original):
    image = Image.fromarray(quantize(composite_srgb(doc),8))
    image.thumbnail((160,96),Image.Resampling.LANCZOS)
    thumbnail = BytesIO()
    image.save(thumbnail,format="PNG")
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent,prefix=".recent-",suffix=".tmp",delete=False) as handle:
            temporary = Path(handle.name)
        with ZipFile(temporary,"w") as archive:
            archive.writestr("edit.json",state)
            archive.writestr("thumbnail.png",thumbnail.getvalue())
            if reuse_original and path.exists():
                # Copy the compressed payload without decoding or recompressing it.
                with ZipFile(path) as previous:
                    with previous.open("capture.npz") as source:
                        with archive.open("capture.npz","w",force_zip64=True) as target:
                            copyfileobj(source,target,1024*1024)
            else:
                with archive.open("capture.npz","w",force_zip64=True) as raw:
                    np.savez_compressed(raw,original=doc.original,white=doc.capture_white_nits)
        with _archive_lock:
            os.replace(temporary,path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_project(path):
    with ZipFile(path) as archive:
        state = json.loads(archive.read("edit.json"))
        if state["version"] != 1:
            raise ValueError("この履歴ファイルの形式には対応していません。")
        with np.load(BytesIO(archive.read("capture.npz")),allow_pickle=False) as capture:
            original,white = capture["original"],capture["white"]
    annotations = [Annotation(**{**item,"start":tuple(item["start"]),
                                 "end":tuple(item["end"]),"color":tuple(item["color"])})
                   for item in state["annotations"]]
    return Document(original,float(white) if white.ndim == 0 else white,
                    Mode(state["mode"]),annotations,state["border"],tuple(state["border_color"]),
                    saved_revision=0 if state.get("exported") else -1)


@dataclass(frozen=True)
class RecentEntry:
    path: Path
    thumbnail: bytes


def list_projects(folder):
    entries = []
    total = skipped = 0
    # Filenames include capture time and sort newest first.
    for path in sorted(folder.glob(f"*{SUFFIX}"),reverse=True):
        try:
            total += path.stat().st_size
            with _archive_lock, ZipFile(path) as archive:
                if archive.getinfo("thumbnail.png").file_size > 256_000:
                    raise ValueError("Invalid thumbnail size")
                entries.append(RecentEntry(path,archive.read("thumbnail.png")))
        except (OSError,BadZipFile,KeyError,ValueError):
            skipped += 1
    return entries,total,skipped

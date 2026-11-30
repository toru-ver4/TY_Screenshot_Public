import json
import os
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from ty_screenshot import recent
from ty_screenshot.color import Mode
from ty_screenshot.document import Annotation, Document
from ty_screenshot.raster import render


@pytest.fixture(scope="module",autouse=True)
def qt():
    app = QApplication.instance() or QApplication([])
    yield app


def test_recent_projects_keep_lossless_original_and_replace_only_latest_edit(tmp_path):
    original = np.tile(np.array([12.5,-.25,.12345678],np.float32),(128,192,1))
    whites = np.full((128,192),80,np.float32)
    whites[:,96:] = 160
    doc = Document(original,whites,Mode.HDR,saved_revision=-1)
    path = recent.new_project_path(tmp_path)
    recent.write_project(path,doc,recent.edit_state(doc),reuse_original=False)
    with ZipFile(path) as archive:
        original_payload = archive.read("capture.npz")
        old_thumbnail = archive.read("thumbnail.png")
    assert len(original_payload) < original.nbytes

    doc.add(Annotation("text",(10,10),(90,70),text="途中の編集",
                       text_horizontal="right",text_vertical="bottom"))
    doc.change_mode(Mode.SDR)
    doc.border = 4
    doc.border_color = (31.25,70,120)
    recent.write_project(path,doc,recent.edit_state(doc),reuse_original=True)
    assert list(tmp_path.iterdir()) == [path]
    with ZipFile(path) as archive:
        assert archive.read("capture.npz") == original_payload
        assert archive.read("thumbnail.png") != old_thumbnail
    loaded = recent.read_project(path)
    assert loaded.mode == Mode.SDR and loaded.annotations == doc.annotations
    assert loaded.border == 4 and loaded.border_color == doc.border_color
    assert loaded.dirty and not loaded.undo()
    np.testing.assert_array_equal(loaded.original, original)
    np.testing.assert_array_equal(loaded.capture_white_nits, whites)
    np.testing.assert_array_equal(render(loaded),render(doc))
    entries,total,skipped = recent.list_projects(tmp_path)
    assert [entry.path for entry in entries] == [path]
    assert total == path.stat().st_size and skipped == 0


def test_failed_replacement_leaves_last_project_readable(tmp_path,monkeypatch):
    path = recent.new_project_path(tmp_path)
    doc = Document(np.zeros((16,16,3),np.float32))
    recent.write_project(path,doc,recent.edit_state(doc),reuse_original=False)
    previous = path.read_bytes()

    def fail(*args):
        raise PermissionError("destination unavailable")

    monkeypatch.setattr(recent.os,"replace",fail)
    doc.border = 2
    with pytest.raises(PermissionError):
        recent.write_project(path,doc,recent.edit_state(doc),reuse_original=True)
    assert path.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [path]


def test_history_reads_old_annotation_opacity_and_persists_highlights(tmp_path):
    path = recent.new_project_path(tmp_path)
    doc = Document(np.zeros((30, 40, 3), np.float32))
    doc.add(Annotation("rectangle", (4, 5), (18, 20)))
    legacy = json.loads(recent.edit_state(doc))
    del legacy["annotations"][0]["opacity"]
    recent.write_project(path, doc, json.dumps(legacy), reuse_original=False)
    loaded = recent.read_project(path)
    assert loaded.annotations[0].opacity == 1

    loaded.add(Annotation("highlighter", (5, 6), (25, 20), opacity=.37))
    recent.write_project(path, loaded, recent.edit_state(loaded), reuse_original=True)
    assert recent.read_project(path).annotations == loaded.annotations

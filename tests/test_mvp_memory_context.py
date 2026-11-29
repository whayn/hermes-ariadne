"""Private storage paths: drifted modes are tightened, symlinks refused (#41 gate).

The recalled-memory recognizer tested here before #83 is gone: the recall block is
opaque request content, copied as it is.
"""

import os
import stat

import pytest

# -- storage paths -------------------------------------------------------------------


def test_mvp_paths_tighten_drifted_modes_but_refuse_symlinks(tmp_path):
    from hermes_ariadne.notes import NoteStore, StorageRefused
    from hermes_ariadne.private_paths import archive_path

    home = tmp_path / "profile"
    (home / "ariadne").mkdir(parents=True)
    os.chmod(home / "ariadne", 0o755)
    archive = home / "ariadne" / "events.sqlite3"
    archive.write_bytes(b"")
    os.chmod(archive, 0o644)
    assert archive_path(home) == archive.absolute()
    assert stat.S_IMODE((home / "ariadne").stat().st_mode) == 0o700
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600

    linked = tmp_path / "linked"
    linked.symlink_to(home)
    with pytest.raises(ValueError):
        archive_path(linked)
    with pytest.raises(StorageRefused):
        NoteStore(linked).add("x")

import os
import time

from clipstudio.settings import _migrate


def test_migrate_copies_newest_old_folder(tmp_path):
    a = tmp_path / "roaming" / "ClipStudio"
    b = tmp_path / "pkg" / "ClipStudio"
    for d, text in ((a, "old"), (b, "new")):
        d.mkdir(parents=True)
        (d / "clipstudio.db").write_text(text)
        (d / "settings.json").write_text(text)
    os.utime(a / "clipstudio.db", (time.time() - 3600,) * 2)
    home = tmp_path / "ClipStudio"
    home.mkdir()
    _migrate(home, [a, b])
    assert (home / "clipstudio.db").read_text() == "new"
    assert (home / "settings.json").read_text() == "new"
    # never overwrites once the new folder has data
    (b / "clipstudio.db").write_text("newer")
    _migrate(home, [a, b])
    assert (home / "clipstudio.db").read_text() == "new"


def test_migrate_nothing_to_copy(tmp_path):
    home = tmp_path / "ClipStudio"
    home.mkdir()
    _migrate(home, [tmp_path / "missing"])
    assert list(home.iterdir()) == []

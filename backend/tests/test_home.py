import os
import sqlite3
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


def _db(path, campaigns, clips):
    path.parent.mkdir(parents=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE campaigns (id INTEGER)")
    con.execute("CREATE TABLE clips (id INTEGER)")
    con.executemany("INSERT INTO campaigns VALUES (?)", [(i,) for i in range(campaigns)])
    con.executemany("INSERT INTO clips VALUES (?)", [(i,) for i in range(clips)])
    con.commit()
    con.close()


def test_migrate_prefers_the_copy_with_campaigns(tmp_path):
    rich = tmp_path / "pkg" / "ClipStudio" / "clipstudio.db"
    poor = tmp_path / "roaming" / "ClipStudio" / "clipstudio.db"
    _db(rich, 1, 5)
    _db(poor, 0, 10)
    os.utime(rich, (time.time() - 3600,) * 2)  # the poor copy was opened more recently
    home = tmp_path / "ClipStudio"
    home.mkdir()
    _migrate(home, [poor.parent, rich.parent])
    con = sqlite3.connect(home / "clipstudio.db")
    assert con.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 1

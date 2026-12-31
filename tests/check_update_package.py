"""Проверка локального пакета после prepare_update.bat. Без ключа владельца и сети."""
import os
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyInstaller.archive.readers import CArchiveReader
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from docami import github_releases as github, installer, updates, __version__
import main as entry
from publisher import OUT


def managed_window(home, source, target):
    """Запуск точки входа из исходников с локальными подстановками профиля и источника."""
    app = QApplication([])
    token = "1" * 32
    ready = home / "updates" / token
    passed = []

    def inspect():
        history = app.activeModalWidget()
        if isinstance(history, entry.HistoryDialog):
            history.accept()
            return
        window = next((w for w in app.topLevelWidgets() if isinstance(w, entry.Window)), None)
        if window and window.updates.installed and ready.exists():
            control = window.updates
            if control.settings.value("updates/last") and not control.busy:
                passed.append(control.available is None)
                window.close()

    timer = QTimer(app, interval=100)
    timer.timeout.connect(inspect)
    timer.start()
    QTimer.singleShot(8000, app.quit)
    with (patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(target)),
          patch.object(sys, "argv", [str(target), "--updated", token]),
          patch.object(entry, "QApplication", return_value=app),
          patch.object(entry.windows_brand, "refresh"), patch.object(entry.windows_registration, "refresh"),
          patch.object(entry, "QStandardPaths") as paths, patch("docami.shell.QStandardPaths", paths),
          patch.object(updates, "source_path", return_value=source)):
        paths.writableLocation.return_value = str(home)
        if entry.main() or passed != [True]:
            raise ValueError("Установленное окно не подтвердило запуск или фоновую проверку.")


def simulate_github(source, cache, key, previous):
    """Выдаём реальные файлы локального пакета вместо ответов GitHub."""
    manifest = updates.metadata(source, key)[0]
    tag = "v" + manifest.version
    repo = "eweyone/Docami"
    releases = github.API + "repos/" + repo + "/releases"
    base = f"https://github.com/{repo}/releases/download/{tag}/"
    files = {path.name: path for path in (source/"latest.json", source/"latest.sig",
                                          source/"releases"/manifest.filename)}
    urls = {base + name: path for name, path in files.items()}
    item = dict(draft=False, prerelease="b" in manifest.version, tag_name=tag,
                published_at="2026-12-30T00:00:00Z",
                assets=[dict(name=p.name, state="uploaded", browser_download_url=url)
                        for url, p in urls.items()])

    def respond(url):
        if url == github.API + github.LOOKUP:
            return BytesIO(json.dumps(dict(id=github.REPOSITORY_ID, full_name=repo)).encode())
        if url == releases + "?per_page=20":
            return BytesIO(json.dumps([item]).encode())
        if url == releases + "/latest":
            return BytesIO(json.dumps(item).encode())
        return urls[url].open("rb")

    remote = updates.source_path()
    with patch.object(github, "open_url", side_effect=respond):
        release = updates.check(remote, cache, key, previous)
        if not release or release.version != __version__ or release.rollback_from:
            raise ValueError("Нужен обычный подписанный пакет текущей версии.")
        updates.download(remote, cache, release)
    return release


def main():
    key = updates.PUBLIC_KEY.read_bytes()
    source = max(OUT.glob(f"*-{__version__}"),
                 key=lambda path: int(path.name.split("-")[0]))
    (ROOT / "output").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / "output") as tmp:
        home = Path(tmp)
        cache = home / "updates"
        target = home / installer.NAME
        target.write_bytes(b"old-version")
        prefs = home / "preferences.ini"
        prefs.write_bytes(b"unchanged")
        previous = "0.0.1b"
        release = simulate_github(source, cache, key, previous)
        entries = CArchiveReader(str(cache / "candidate.exe"))
        if entries.extract(str(Path("config") / updates.PUBLIC_KEY.name)) != key:
            raise ValueError("В сборке другой открытый ключ.")
        helper = cache / "apply.exe"
        helper.write_bytes(target.read_bytes())
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(helper)), \
                patch.object(QMessageBox, "warning") as warn, patch.object(entry.windows_registration, "refresh"):
            if installer.helper(home, previous, restart=False):
                raise ValueError(warn.call_args)
        updates.validate_file(target, release)
        if (home / "backup" / installer.NAME).read_bytes() != b"old-version":
            raise ValueError("Резервная копия не совпадает.")
        if prefs.read_bytes() != b"unchanged" or updates.check(source, cache, key):
            raise ValueError("Проверьте сохранение настроек и повторное обновление.")
        prefs.write_text("[General]\n", encoding="utf-8")
        managed_window(home, source, target)
        print("OK", source.name, release.size, "bytes")


if __name__ == "__main__":
    main()

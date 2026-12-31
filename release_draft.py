"""Создание черновика для одного проверенного пакета. В EXE не входит."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from PyInstaller.archive.readers import CArchiveReader

from docami import CHANGELOG, NAME, __version__
from docami.github_releases import LOOKUP, repository_name
from docami.history import releases
from docami.updates import PUBLIC_KEY, digest, metadata, validate_file


def gh(*args, cwd=None, notes=None):
    cli = Path(os.environ["ProgramFiles"]) / "GitHub CLI" / "gh.exe"
    if not cli.is_file():
        cli = shutil.which("gh.exe")
    if not cli:
        raise ValueError("Установите GitHub CLI командой winget install --id GitHub.cli -e")
    try:
        result = subprocess.run(
            [cli, *args], cwd=cwd, input=notes.encode("utf-8") if notes else None,
            capture_output=True, timeout=600,
            env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1",
                     GH_HOST="github.com", GH_DEBUG=""))
    except subprocess.TimeoutExpired as exc:
        raise ValueError("GitHub не ответил вовремя. Проверьте раздел Releases.") from exc
    if result.returncode:
        if result.returncode == 4 or b"gh auth login" in result.stderr:
            raise ValueError("Выполните gh auth login --hostname github.com --web")
        if args[-1].endswith("/git/ref/heads/main"):
            raise ValueError("Проверьте доступ к репозиторию и загрузите исходники в ветку main.")
        raise ValueError("Ошибка GitHub CLI. Проверьте сеть, права на запись и черновики в Releases.")
    return result.stdout.decode("utf-8").strip()


def api(repo, path):
    return json.loads(gh("api", "--hostname", "github.com", f"repos/{repo}/{path}"))


def find_release(repo, tag):
    page = 1
    while True:
        items = api(repo, f"releases?per_page=100&page={page}")
        for item in items:
            if item["tag_name"] == tag:
                return item
        if len(items) < 100:
            return None
        page += 1


def missing_files(item, tag, body, files):
    if not item or item["draft"] is not True or item["tag_name"] != tag:
        raise ValueError("Нет подходящего черновика. Опубликованные выпуски изменять нельзя.")
    if (item["name"] != f"{NAME} {__version__}" or item["prerelease"] != ("b" in __version__)
            or (item["body"] or "").replace("\r\n", "\n").strip() != body):
        raise ValueError("Описание или параметры черновика отличаются. Проверьте его на GitHub.")
    missing = dict(files)
    for asset in item["assets"]:
        path = missing.pop(asset["name"], None)
        if (not path or asset["state"] != "uploaded" or asset["size"] != path.stat().st_size
                or asset.get("digest") != "sha256:" + digest(path)):
            raise ValueError("Вложения черновика отличаются. Проверьте файлы на GitHub.")
    return list(missing)


def create_draft(folder, key):
    release, raw, sig = metadata(folder, key)
    if release.version != __version__ or release.rollback_from:
        raise ValueError("Для черновика нужен обычный пакет текущей версии.")
    entry = releases()[0]
    body = "\n\n".join("### " + title + "\n" + "\n".join("- " + line for line in points)
                       for title, points in entry.groups)
    tag = "v" + __version__
    # Передаём CLI только три проверенные копии с фиксированными именами.
    with TemporaryDirectory(dir=folder.parent) as tmp:
        work = Path(tmp)
        exe = work / release.filename
        shutil.copyfile(folder / "releases" / release.filename, exe)
        validate_file(exe, release)
        archive = CArchiveReader(str(exe))
        if (archive.extract(str(Path("config") / PUBLIC_KEY.name)) != key or
                archive.extract("CHANGELOG.md") != CHANGELOG.read_bytes()):
            raise ValueError("Ключ или история внутри EXE отличаются. Проверьте версию сборки.")
        (work / "latest.json").write_bytes(raw)
        (work / "latest.sig").write_bytes(sig)
        files = {name: work / name for name in (exe.name, "latest.json", "latest.sig")}

        repo = repository_name(json.loads(gh("api", "--hostname", "github.com", LOOKUP)))
        print(f"Проверяю черновик {repo} {tag}…")
        item = find_release(repo, tag)
        if item is None:
            commit = api(repo, "git/ref/heads/main")["object"]["sha"]
            flags = ["--prerelease"] if "b" in __version__ else []
            gh("release", "create", tag, *files, "--repo", "github.com/" + repo, "--draft", "--target", commit,
               "--title", f"{NAME} {__version__}", "--notes-file", "-", *flags, notes=body, cwd=work)
            item = find_release(repo, tag)
        else:
            missing = missing_files(item, tag, body, files)
            if missing:
                gh("release", "upload", tag, *missing, "--repo", "github.com/" + repo, cwd=work)
                item = find_release(repo, tag)
        if missing_files(item, tag, body, files):
            raise ValueError("В черновике не хватает файлов. Повторите подготовку черновика.")
        print("Черновик готов. Три вложения проверены. Выпуск не опубликован.")
        print(item["html_url"])

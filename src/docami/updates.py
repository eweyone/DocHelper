"""Подписанные выпуски. Единственная операция с источником — чтение."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import ROOT, LEGACY_PRODUCT, DOCAMI_PRODUCT, PRODUCT, NAME, __version__, windows_version
from .progress import report
from . import github_releases as github
from .github_releases import UpdateError

PUBLIC_KEY = ROOT / "config" / "update.pub"
LIMIT = 512 * 1024**2
MAX_METADATA = 65536


def source_path():
    """В тестах вместо GitHub можно подставить локальную папку."""
    return github.GitHub()


@dataclass(frozen=True)
class Release:
    sequence: int
    version: str
    size: int
    sha256: str
    notes: str
    rollback_from: str = ""
    product: str = PRODUCT

    @property
    def filename(self):
        # Имя вложения входит в протокол обновлений, в профиле оно не используется.
        prefix = self.product.split("/", 1)[0]
        return f"{prefix}-{self.version}-{self.sequence}.exe"

    def applies(self, current):
        if self.rollback_from:
            return self.rollback_from == current
        return windows_version(self.version) > windows_version(current)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_limited(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("Слишком большой файл описания выпуска.")
    return data


def verify(raw, signature, key):
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, raw)
    except (InvalidSignature, ValueError) as exc:
        raise UpdateError("Подпись выпуска не подтверждена. Повторите проверку позже.") from exc
    try:
        fields = json.loads(raw)
        release = Release(**fields)
        if (fields.get("product") not in (LEGACY_PRODUCT, DOCAMI_PRODUCT)
                or type(release.sequence) is not int or not 0 < release.sequence < 2**63
                or type(release.size) is not int or not 0 < release.size <= LIMIT
                or not re.fullmatch("[0-9a-f]{64}", release.sha256)
                or not isinstance(release.notes, str)
                or not isinstance(release.rollback_from, str)):
            raise ValueError
        for version in (release.version, release.rollback_from or release.version):
            if len(version) > 28 or not version.isascii():
                raise ValueError
            windows_version(version)
        if release.rollback_from and windows_version(release.version) >= windows_version(release.rollback_from):
            raise ValueError
        return release
    except (TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise UpdateError(f"Неверное описание выпуска {NAME}.") from exc


def metadata(folder, key):
    raw = read_limited(folder / "latest.json", MAX_METADATA)
    sig = read_limited(folder / "latest.sig", 64)
    return verify(raw, sig, key), raw, sig


def atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
        tmp.write(data)
        tmp.close()
        Path(tmp.name).replace(path)


def validate_file(path, release):
    if path.stat().st_size != release.size or digest(path) != release.sha256:
        raise UpdateError("Размер или контрольная сумма EXE не совпадает. Установка отменена.")


def remember(cache, release):
    # Номер распоряжения растёт даже при намеренном возврате старой версии.
    state = cache / "seen.json"
    if state.exists():
        last = json.loads(state.read_bytes())
        if release.sequence < last["sequence"] or (
                release.sequence == last["sequence"] and release.sha256 != last["sha256"]):
            raise UpdateError("На сервере устаревший или конфликтующий выпуск.")
    atomic(state, json.dumps(dict(sequence=release.sequence, sha256=release.sha256)).encode())


def check(source, cache, key, current=__version__):
    if isinstance(source, github.GitHub):
        beta = "b" in current
        assets = github.latest(beta)
        if assets is None:
            return None
        try:
            raw = github.read_url(assets["latest.json"], MAX_METADATA)
            sig = github.read_url(assets["latest.sig"], 64)
            release = verify(raw, sig, key)
            url = assets[release.filename]
        except KeyError as exc:
            raise UpdateError("В выпуске GitHub отсутствует обязательный файл.") from exc
        if not beta and "b" in release.version:
            raise UpdateError("Бета-обновление не подходит для стабильной версии.")
    else:
        release, raw, sig = metadata(source, key)
    cache.mkdir(parents=True, exist_ok=True)
    remember(cache, release)
    if not release.applies(current):
        return None
    if (cache / "failed").exists() and (cache / "failed").read_text() == str(release.sequence):
        raise UpdateError("Эта сборка не запустилась. Восстановлена прежняя версия. Дождитесь следующего выпуска.")
    atomic(cache / "latest.json", raw)
    atomic(cache / "latest.sig", sig)
    if isinstance(source, github.GitHub):
        source.exe_url = url
    return release


def download(source, cache, release):
    target = cache / "candidate.exe"
    report("Скачиваем обновление", 0, release.size, "МБ")
    if target.exists() and target.stat().st_size == release.size and digest(target) == release.sha256:
        report("Обновление уже загружено", release.size, release.size, "МБ")
        return
    if shutil.disk_usage(cache).free < release.size * 2 + 64 * 1024**2:
        raise UpdateError("Недостаточно места для загрузки и резервной копии.")
    with NamedTemporaryFile(dir=cache, delete_on_close=False) as tmp:
        opened = (source.open_exe(release.filename) if isinstance(source, github.GitHub)
                  else (source / "releases" / release.filename).open("rb"))
        with opened as stream:
            left = release.size
            # HTTPResponse.read может ждать заполнения целого буфера на медленной сети.
            read = getattr(stream, "read1", stream.read)
            while left:
                chunk = read(min(left, 64*1024))
                if not chunk:
                    raise UpdateError("Файл обновления скопирован не полностью.")
                tmp.write(chunk)
                left -= len(chunk)
                report("Скачиваем обновление", release.size-left, release.size, "МБ")
            if stream.read(1):
                raise UpdateError("Неверный размер обновления.")
        tmp.close()
        report("Проверка загруженного файла…")
        validate_file(Path(tmp.name), release)
        Path(tmp.name).replace(target)
        report("Обновление загружено", release.size, release.size, "МБ")


def staged(cache, key, current=__version__):
    release = metadata(cache, key)[0]
    if not release.applies(current):
        raise UpdateError("Обновление не подходит для установленной версии.")
    remember(cache, release)
    validate_file(cache / "candidate.exe", release)
    return release

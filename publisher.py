"""Инструменты владельца. Только команда draft обращается к GitHub."""
import ctypes as ct
from dataclasses import asdict
from datetime import datetime
from getpass import getpass
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT / "src"))
from docami import __version__, windows_version, PRODUCT
from docami.updates import (PUBLIC_KEY, Release, digest, metadata, atomic,
                               validate_file, MAX_METADATA, verify)

LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME = LOCAL / "DocamiPublisher" / "v2"
PRIVATE = HOME / "signing.dpapi"
DIST = PROJECT / "dist"
# Прошлые пакеты подписаны другим ключом. Не смешиваем две истории.
OUT = DIST / "transfer-docami"
RECEIPT = PROJECT / "build" / "verified.json"


def local(path):
    resolved = path.resolve()
    if resolved.drive.startswith("\\\\") or ct.windll.kernel32.GetDriveTypeW(resolved.anchor) != 3:
        raise ValueError("Для подготовки выпуска требуется локальный диск.")
    return resolved


class Blob(ct.Structure):
    _fields_ = [("length", ct.c_uint32), ("data", ct.c_void_p)]


def dpapi(data, protect):
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    func = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    buf = ct.create_string_buffer(data)
    original, result = Blob(len(data), ct.addressof(buf)), Blob()
    if not func(ct.byref(original), None, None, None, None, 1, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(result.data, result.length)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


def keypair():
    if not PRIVATE.is_file():
        raise ValueError("На этом ПК нет ключа подписи Docami. Для переноса используйте restore_keys.bat.")
    key = Ed25519PrivateKey.from_private_bytes(dpapi(PRIVATE.read_bytes(), False))
    if PUBLIC_KEY.read_bytes() != key.public_key().public_bytes_raw():
        raise ValueError("Ключ владельца не соответствует открытому ключу программы.")
    return key


def setup(restore=False):
    HOME.mkdir(parents=True, exist_ok=True)
    if PRIVATE.exists():
        if restore:
            raise ValueError("Ключ уже существует. Замена запрещена.")
        keypair()
        print("Существующая пара ключей проверена.")
        return
    if restore:
        if not PUBLIC_KEY.is_file():
            raise ValueError(f"Скопируйте открытый ключ {PUBLIC_KEY.name} с ПК издателя в папку config.")
        path = local(Path(input("Путь к резервной копии PEM: ").strip().strip('"')))
        key = serialization.load_pem_private_key(path.read_bytes(), getpass("Пароль: ").encode())
        if not isinstance(key, Ed25519PrivateKey) or key.public_key().public_bytes_raw() != PUBLIC_KEY.read_bytes():
            raise ValueError("Эта копия не подходит для ключа издателя.")
    else:
        if PUBLIC_KEY.exists() or OUT.exists():
            raise ValueError("Выпуски или открытый ключ Docami уже существуют. Используйте restore_keys.bat.")
        PUBLIC_KEY.parent.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
    sealed = dpapi(key.private_bytes_raw(), True)
    if dpapi(sealed, False) != key.private_bytes_raw():
        raise ValueError("Не удалось защитить ключ Windows.")
    with PRIVATE.open("xb") as file:
        file.write(sealed)
    if not restore:
        with PUBLIC_KEY.open("xb") as file:
            file.write(key.public_key().public_bytes_raw())
    keypair()
    print("Ключ защищён Windows. Сделайте резервную копию через backup_key.bat.")


def backup():
    key = keypair()
    password = getpass("Пароль резервной копии (от 12 символов): ")
    if len(password) < 12 or password != getpass("Повторите пароль: "):
        raise ValueError("Пароли не совпадают или пароль слишком короткий.")
    data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.BestAvailableEncryption(password.encode()))
    path = HOME / f"backup-{datetime.now():%Y%m%d-%H%M%S}.pem"
    with path.open("xb") as file:
        file.write(data)
    print("Храните отдельно от сборок и пароля. Не переносите в Public.", path)


def record_build(exe):
    atomic(RECEIPT, json.dumps(dict(product=PRODUCT, version=__version__, exe=exe.name, sha256=digest(exe),
                                   key=PUBLIC_KEY.read_bytes().hex())).encode())


def make_package(out, exe, release, key):
    raw = json.dumps(asdict(release), ensure_ascii=False, indent=2).encode()
    sig = key.sign(raw)
    if len(raw) > MAX_METADATA:
        raise ValueError("Сократите запись в истории изменений.")
    verify(raw, sig, key.public_key().public_bytes_raw())
    target = out / f"{release.sequence}-{release.version}"
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as name:
        work = Path(name) / "package"
        (work / "releases").mkdir(parents=True)
        copy = work / "releases" / release.filename
        shutil.copyfile(exe, copy)
        validate_file(copy, release)
        (work / "latest.sig").write_bytes(sig)
        (work / "latest.json").write_bytes(raw)
        work.rename(target)
    return target


def prepare(rollback=False, *, reuse=False):
    key = keypair()
    pub = key.public_key().public_bytes_raw()
    previous = []
    if OUT.exists():
        for path in OUT.glob("[0-9]*-*"):
            local(path)
            previous.append((metadata(path, pub)[0], path))
    previous.sort(key=lambda pair: pair[0].sequence, reverse=True)
    latest = previous[0][0] if previous else None
    if reuse and latest and latest.version == __version__ and not latest.rollback_from:
        print("Используется ранее подписанный пакет этой версии:", previous[0][1])
        return previous[0][1]
    sequence = max(time.time_ns() // 1_000_000, latest.sequence + 1 if latest else 1)
    if rollback:
        if not latest:
            raise ValueError("Нет ранее подготовленных выпусков.")
        choices = [(r, p) for r, p in previous if not r.rollback_from
                   and windows_version(r.version) < windows_version(latest.version)]
        if not choices:
            raise ValueError("Нет более раннего подписанного выпуска.")
        for n, (r, _) in enumerate(choices, 1):
            print(n, r.version)
        index = int(input(f"Возврат с {latest.version}. Номер выбранной сборки: "))
        if not 1 <= index <= len(choices):
            raise ValueError("Неверный номер.")
        old, path = choices[index - 1]
        exe = local(path / "releases" / old.filename)
        validate_file(exe, old)
        release = Release(sequence, old.version, old.size, old.sha256,
                          f"Владелец рекомендует вернуться с {latest.version} на {old.version}.",
                          latest.version)
    else:
        from docami.history import releases
        if not RECEIPT.is_file():
            raise ValueError("Сначала выполните build.bat.")
        info = json.loads(RECEIPT.read_bytes())
        exe = local(DIST / info["exe"])
        if (info.get("product") != PRODUCT or exe.parent != DIST.resolve() or exe.suffix != ".exe" or info["version"] != __version__
                or info["key"] != pub.hex() or digest(exe) != info["sha256"]):
            raise ValueError("Сборка или ключ изменились. Повторите build.bat.")
        if any(windows_version(r.version) >= windows_version(__version__) for r, _ in previous):
            raise ValueError("Версия уже подготовлена. Используйте готовую папку или повысьте версию.")
        notes = "\n".join(f"• {line}" for _, points in releases()[0].groups for line in points)
        release = Release(sequence, __version__, exe.stat().st_size, info["sha256"], notes)
    target = make_package(OUT, exe, release, key)
    print("Готова локальная папка для ручного переноса:", target)
    print("Вложения для одного выпуска GitHub:", release.filename, "из releases, latest.sig и latest.json.")
    return target


def draft():
    from release_draft import create_draft
    folder = prepare(reuse=True)
    try:
        create_draft(folder, PUBLIC_KEY.read_bytes())
    except (OSError, ValueError, KeyError, EOFError):
        print("Пакет сохранён. Для повторной попытки без пересборки выполните")
        print(r".\.venv\Scripts\python.exe -B publisher.py draft")
        raise


def main(args):
    for folder in (HOME, OUT, PUBLIC_KEY.parent, RECEIPT.parent):
        local(folder)
    target = {"setup": setup, "backup": backup, "restore": lambda: setup(True),
              "prepare": prepare, "draft": draft, "rollback": lambda: prepare(True)}[args[0]]()
    if target and "--open" in args[1:]:
        try:
            os.startfile(str(target))
        except OSError:
            print("Не удалось открыть Проводник. Откройте готовую папку по пути выше.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, IndexError, EOFError) as exc:
        print("Операция отменена.", exc)
        sys.exit(1)

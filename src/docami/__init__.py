"""Docami для Windows."""
from pathlib import Path
import re
import sys

ROOT = Path(sys._MEIPASS) if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[2]

NAME = "Docami"
PROFILE = NAME
# Только для поиска настроек и ярлыков при ручной установке поверх 0.5.1b.
LEGACY_PROFILE = "DocHelperDocuments"
PRODUCT = NAME + "/windows-x64/v1"
CHANGELOG = ROOT / "CHANGELOG.md"
ASSETS = ROOT / "assets"


def windows_version(version):
    match=re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(b([1-9]\d*)?)?",version)
    if not match:
        raise ValueError(f"Некорректная версия {version}. Примеры допустимых номеров — 0.2.2b, 0.2.2b2 и 1.0.0")
    numbers=tuple(map(int,match.group(1,2,3)))
    revision=int(match[5] or 1) if match[4] else 65535
    if max(numbers)>65535 or (match[4] and revision>=65535):
        raise ValueError("Номер версии не помещается в формат Windows")
    return (*numbers,revision)


def current_version():
    for line in CHANGELOG.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("## "):
            return line.strip()[3:].split("|",1)[0].strip()
    raise ValueError(f"В {CHANGELOG.name} нет заголовка выпуска")


__version__=current_version()
__windows_version__=windows_version(__version__)

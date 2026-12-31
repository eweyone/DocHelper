"""Сборка только из кода, перечисленных настроек и ресурсов Docami."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from importlib.metadata import distribution
from tempfile import TemporaryDirectory
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"src"))
from docami import __version__, __windows_version__, PROFILE, NAME, ASSETS, CHANGELOG
from docami.history import releases
from publisher import DIST, RECEIPT, PUBLIC_KEY, record_build

CONFIG = (PUBLIC_KEY.name,)
ALLOWED_MODULES = sys.stdlib_module_names | {
    "docami", "olefile", "_pyi_rth_utils", "PySide6", "shiboken6", "cryptography",
    "pypdfium2", "pypdfium2_cfg", "pypdfium2_raw",
}


def check_modules(modules):
    roots = {item.split(".")[0] for item in modules}
    if "docami" not in roots or roots - ALLOWED_MODULES:
        raise RuntimeError("Неверный состав модулей продукта.")


def main():
    os.chdir(ROOT)
    RECEIPT.parent.mkdir(parents=True, exist_ok=True)
    RECEIPT.unlink(missing_ok=True)
    if not PUBLIC_KEY.exists() or PUBLIC_KEY.stat().st_size != 32:
        raise RuntimeError(f"Скопируйте открытый ключ издателя {PUBLIC_KEY.name} в папку config.")
    releases()
    dist=DIST
    dist.mkdir(parents=True,exist_ok=True)
    name=f"{NAME.replace(' ','')}-{__version__}"
    # Не удаляем прошлые сборки или книги пользователя.
    target=dist/f"{name}.exe"
    revision=1
    while target.exists():
        revision+=1
        target=dist/f"{name}-r{revision}.exe"
    with TemporaryDirectory(dir=ROOT) as temp:
        staging=Path(temp)
        info=staging/"version.txt"
        info.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={__windows_version__}, prodvers={__windows_version__},
    mask=0x3f, flags={2 if 'b' in __version__ else 0}, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('041904B0',[
    StringStruct('FileDescription','{NAME}'),
    StringStruct('ProductName','{NAME}'),
    StringStruct('OriginalFilename','{PROFILE}.exe'),
    StringStruct('FileVersion','{__version__}'),
    StringStruct('ProductVersion','{__version__}')])]),
    VarFileInfo([VarStruct('Translation',[1049,1200])])])""",encoding="utf-8")
        for folder in ("config","assets"):
            (staging/folder).mkdir()
        for filename in CONFIG:
            shutil.copyfile(ROOT/"config"/filename, staging/"config"/filename)
        for pattern in ("*.svg","*.qss","app.ico"):
            for path in ASSETS.glob(pattern):
                shutil.copyfile(path,staging/"assets"/path.name)
        args=[sys.executable,"-m","PyInstaller","--onefile","--windowed",
              "--noupx","--name",PROFILE,"--icon",str(ASSETS/"app.ico"),
              "--version-file",str(info),"--add-data",str(CHANGELOG)+";.",
              "--add-data",str(ROOT/"docs/THIRD_PARTY.md")+";.",
              "--specpath",temp,"--workpath",str(RECEIPT.parent/"onefile"),"--distpath",temp,
              "--exclude-module","tkinter","--exclude-module","PySide6.QtTest",
              "--log-level","WARN"]
        for folder in ("assets","config"):
            args.extend(["--add-data",str(staging/folder)+";"+folder])
        package = distribution("pypdfium2")
        license_dir = next(p for p in package.files if p.parts[1:2] == ("licenses",))
        licenses = package.locate_file(license_dir.parts[0]) / "licenses"
        args.extend(["--add-data", str(licenses)+";licenses/pypdfium2"])
        for component in ("olefile", "cryptography", "cffi", "pycparser"):
            package = distribution(component)
            for entry in package.files:
                if entry.name.startswith("LICENSE") and (component != "olefile" or ".dist-info" in str(entry)):
                    args.extend(["--add-data", str(package.locate_file(entry))+";licenses/"+component])
        subprocess.run(args+[str(ROOT/"src/main.py")],check=True)
        exe=staging/(PROFILE+".exe")
        archive=CArchiveReader(str(exe))
        entries=archive.toc
        check_modules(archive.open_embedded_archive("PYZ.pyz").toc)
        if {Path(k).name for k in entries if Path(k).parent == Path("config")} != set(CONFIG):
            raise RuntimeError("Неверный состав настроек.")
        if archive.extract(str(Path("config") / PUBLIC_KEY.name)) != PUBLIC_KEY.read_bytes():
            raise RuntimeError("Открытый ключ в сборке отличается от ключа издателя.")
        if {p for p in entries if Path(p).suffix.lower() == ".md" and Path(p).parts[0] != "licenses"} != {
                CHANGELOG.name, "THIRD_PARTY.md"}:
            raise RuntimeError("Неверный состав документации.")
        for path in entries:
            if Path(path).suffix.lower() in {".xlsx",".xls",".xlsm",".tsv",".log",".ini",".docx",
                                             ".pem",".dpapi",".key",".pfx"}:
                raise RuntimeError(f"Посторонний файл в сборке: {path}")
        smoke=staging/"Проверка запуска"
        smoke.mkdir()
        subprocess.run([str(exe),"--self-test"],cwd=smoke,check=True,timeout=90)
        exe.rename(target)
        record_build(target)
    print(target)


if __name__=="__main__":
    main()

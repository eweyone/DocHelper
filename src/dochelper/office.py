"""Экспорт копии через отдельный экземпляр Word или Excel для Windows."""
import os
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .files import ReportError

# Только постоянный текст команды. Пути с пробелами и кавычками передаются как данные.
EXPORT = r"""
$ErrorActionPreference = 'Stop'
$word = $env:DOCHELPER_KIND -eq 'Word'
$app = $null
$doc = $null
try {
    $app = New-Object -ComObject ($env:DOCHELPER_KIND + '.Application')
    $app.Visible = $false
    $app.AutomationSecurity = 3
    if ($word) {
        $app.DisplayAlerts = 0
        $doc = $app.Documents.Open($env:DOCHELPER_FROM, $false, $true, $false)
        $doc.ExportAsFixedFormat($env:DOCHELPER_TO, 17)
    } else {
        $app.DisplayAlerts = $false
        $app.EnableEvents = $false
        $doc = $app.Workbooks.Open($env:DOCHELPER_FROM, 0, $true)
        $output = $doc
        if ($env:DOCHELPER_SHEET) {
            $output = $doc.Worksheets.Item([string]$env:DOCHELPER_SHEET)
        }
        foreach ($sheet in $doc.Worksheets) {
            if ($env:DOCHELPER_SHEET -and $sheet.Name -ne $env:DOCHELPER_SHEET) { continue }
            if ($env:DOCHELPER_ORIENTATION -ne '0') {
                $sheet.PageSetup.Orientation = [int]$env:DOCHELPER_ORIENTATION
            }
            if ($env:DOCHELPER_FIT -eq '1') {
                $sheet.PageSetup.Zoom = $false
                $sheet.PageSetup.FitToPagesWide = 1
                $sheet.PageSetup.FitToPagesTall = $false
            }
        }
        $output.ExportAsFixedFormat(0, $env:DOCHELPER_TO)
    }
} finally {
    try {
        if ($null -ne $doc) { $doc.Close($false) }
    } finally {
        if ($null -ne $app) { $app.Quit() }
    }
}
"""


def installed(kind):
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, kind + r".Application\CLSID"):
            return True
    except OSError:
        return False


def passive_package(path):
    """Документы с активными объектами и связями читаем только своим парсером."""
    with ZipFile(path) as book:
        if sum(i.file_size for i in book.infolist()) > 128 * 1024**2:
            raise ReportError("Распакованный документ превышает 128 МБ.")
        names = {name.lower() for name in book.namelist()}
        if len(names) != len(book.namelist()) or "[content_types].xml" not in names:
            return False
        for item in book.infolist():
            name = item.filename.lower()
            if any(part in name for part in ("vba", "macrosheet", "external", "connection",
                                              "querytable", "embedding", "activex", "customui")):
                return False
            if not name.endswith((".xml", ".rels")):
                if not name.endswith((".jpg", ".jpeg", ".png", ".gif", ".bmp")):
                    return False
                continue
            root = ET.fromstring(book.read(item))
            for node in root.iter():
                tag = node.tag.split("}")[-1].lower()
                if tag == "relationship":
                    target = node.get("Target", "")
                    if (node.get("TargetMode", "").lower() == "external" or ":" in target
                            or target.startswith("//") or "\\" in target):
                        return False
                if tag == "definedname" and node.get("name") in (
                        "_xlnm.Print_Area", "_xlnm.Print_Titles", "_xlnm._FilterDatabase"):
                    if re.fullmatch(r"[\w '$!:.,]+", node.text or ""):
                        continue
                if tag in {"fldsimple", "instrtext", "altchunk", "object", "mailmerge",
                           "definedname", "formula", "formula1", "formula2"}:
                    return False
                if tag == "f":
                    # Только арифметика, локальные адреса и базовые агрегаты.
                    expression = (node.text or "").upper()
                    if not re.fullmatch(r"[A-Z0-9$:.+\-*/,() ]*", expression):
                        return False
                    calls = re.findall(r"([A-Z0-9]+)\s*\(", expression)
                    if set(calls) - {"SUM", "MIN", "MAX", "COUNT", "AVERAGE", "ROUND"}:
                        return False
                if "macroenabled" in node.get("ContentType", "").lower():
                    return False
    return True


def export_pdf(source, target, *, sheet=None, orientation=0, fit=False):
    kind = "Word" if source.suffix.lower() == ".docx" else "Excel"
    if not installed(kind) or not passive_package(source):
        return None
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, DOCHELPER_FROM=str(source), DOCHELPER_TO=str(target), DOCHELPER_KIND=kind,
               DOCHELPER_SHEET=sheet or "", DOCHELPER_ORIENTATION=str(orientation), DOCHELPER_FIT=str(int(fit)))
    import pypdfium2 as pdf
    try:
        subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command", EXPORT],
                       creationflags=subprocess.CREATE_NO_WINDOW, env=env, check=True, timeout=90,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with pdf.PdfDocument(target) as document:
            if len(document):
                return "Microsoft " + kind
    except (OSError, subprocess.SubprocessError, pdf.PdfiumError):
        pass
    return None

"""Безопасное чтение текста и внутренних связей DOCX без запуска Word."""
from xml.etree import ElementTree as ET

from .files import ReportError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def read_part(book, path):
    if path not in book.NameToInfo:
        return ET.Element("empty")
    if book.getinfo(path).file_size > 12 * 1024 * 1024:
        raise ReportError("Слишком большой текст DOCX. Разделите документ на части.")
    return ET.fromstring(book.read(path))


def paragraph_text(root):
    tokens = {W+"tab": "\t", W+"br": "\n", W+"cr": "\n"}
    return "\n".join("".join((n.text or "") if n.tag == W+"t" else tokens.get(n.tag, "")
                             for n in p.iter()) for p in root.iter(W+"p"))


def document_links(book):
    links = {}
    for link in read_part(book, "word/_rels/document.xml.rels"):
        if link.get("TargetMode", "Internal") != "Internal":
            continue
        path = link.get("Target", "")
        if path.startswith("/word/"):
            path = path[6:]
        if path and not any(p in ("", ".", "..") for p in path.split("/")) and "\\" not in path:
            links[link.get("Id")] = "word/" + path
    return links


def headers_footers(book, body, links):
    """Ключом служит место назначения. Имена XML и номера связей у версий различаются."""
    cache, result = {}, {}
    remaining = 12 * 1024**2
    sections = body.findall(f".//{W}p/{W}pPr/{W}sectPr") + body.findall(W+"sectPr")
    for number, section in enumerate(sections, 1):
        for kind, tag in (("header", "hdr"), ("footer", "ftr")):
            for ref in section.findall(W+kind+"Reference"):
                path = links.get(ref.get(REL+"id"))
                if not path or path not in book.NameToInfo:
                    continue
                if path not in cache:
                    remaining -= book.getinfo(path).file_size
                    if remaining < 0:
                        raise ReportError("Слишком большой объём колонтитулов DOCX.")
                    root = read_part(book, path)
                    if root.tag != W+tag:
                        raise ReportError("Проверьте связи колонтитулов DOCX.")
                    cache[path] = paragraph_text(root)
                result[number, kind, ref.get(W+"type", "default")] = cache[path]
    return result

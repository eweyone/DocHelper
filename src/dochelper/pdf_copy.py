"""Копия растровых страниц PDF в Word без подсветки и повторного сжатия."""
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

from dochelper.files import ReportError
from dochelper import ROOT
from .progress import report

OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006"
TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="png" ContentType="image/png"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""


def section(width, height):
    orientation = "landscape" if width>height else "portrait"
    return f"""<w:sectPr><w:type w:val="nextPage"/>
<w:pgSz w:w="{round(width*20)}" w:h="{round(height*20)}" w:orient="{orientation}"/>
<w:pgMar w:top="0" w:right="0" w:bottom="0" w:left="0" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>"""


def picture(index, width, height, last):
    size = f'cx="{round(width*12700)}" cy="{round(height*12700)}"'
    end = section(width,height)
    return f"""<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>
{'' if last else end}</w:pPr><w:r><w:drawing>
<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1"
 behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">
<wp:simplePos x="0" y="0"/>
<wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH>
<wp:positionV relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionV>
<wp:extent {size}/><wp:wrapNone/><wp:docPr id="{index}" name="Страница {index}"/>
<a:graphic><a:graphicData uri="{DRAW}/picture"><pic:pic>
<pic:nvPicPr><pic:cNvPr id="{index}" name="page{index}.png"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip r:embed="rId{index}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {size}/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>
</pic:pic></a:graphicData></a:graphic></wp:anchor></w:drawing></w:r></w:p>{end if last else ''}"""


def write_copy(doc, target):
    target = target.with_suffix(".docx").resolve()
    app = Path(sys.executable).parent if getattr(sys,"frozen",False) else ROOT
    if target.parent == app or (getattr(sys,"frozen",False) and target.is_relative_to(app)):
        raise ReportError("Выберите папку вне программы.")
    return prepare_copy(doc, target)


def prepare_copy(doc, target):
    """Формируем DOCX в рабочей папке до выбора места сохранения."""
    if target.exists():
        raise ReportError("Файл с таким именем уже существует. Укажите новое имя.")
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        parts, links = [], []
        with ZipFile(temp,"w") as archive:
            archive.writestr("[Content_Types].xml",TYPES)
            archive.writestr("_rels/.rels",f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
                             f'Type="{OFFICE}/officeDocument" Target="word/document.xml"/></Relationships>')
            for i,(page,(width,height)) in enumerate(zip(doc.pages,doc.dimensions),1):
                report("Создание Word", i-1, len(doc.pages), "Страниц готово")
                scale = min(1,1584/max(width,height))
                parts.append(picture(i,width*scale,height*scale,i==len(doc.pages)))
                links.append(f'<Relationship Id="rId{i}" Type="{OFFICE}/image" Target="media/page{i}.png"/>')
                archive.writestr(f"word/media/page{i}.png",page)
            archive.writestr("word/_rels/document.xml.rels",
                             f'<Relationships xmlns="{PACKAGE}">{"".join(links)}</Relationships>')
            archive.writestr("word/document.xml",f"""<w:document
xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="{OFFICE}"
xmlns:wp="{DRAW}/wordprocessingDrawing" xmlns:a="{DRAW}/main" xmlns:pic="{DRAW}/picture">
<w:body>{"".join(parts)}</w:body></w:document>""",ZIP_DEFLATED)
        # В Windows rename отказывается заменять файл, созданный во время записи.
        temp.rename(target)
    finally:
        temp.unlink(missing_ok=True)
    return target

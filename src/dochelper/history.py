"""История выпусков. Небольшой текстовый формат без HTML и внешних ссылок."""
from dataclasses import dataclass, field
from datetime import datetime
import re

from PySide6.QtCore import QDate, QLocale, Qt
from PySide6.QtWidgets import QDialog, QScrollArea, QWidget
from . import NAME, __version__, CHANGELOG, windows_version
from .widgets import box, button, label, panel, row


@dataclass
class Release:
    version: str
    date: QDate
    groups: list[tuple[str,list[str]]] = field(default_factory=list)


def releases(path=CHANGELOG):
    items=[]
    previous=None
    for number,line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(),1):
        line=line.strip()
        if not line or line.startswith("# "):
            continue
        header=re.fullmatch(r"## (\d+\.\d+\.\d+[a-z0-9.-]*)\s*\|\s*(\d{2}\.\d{2}\.\d{4})",line)
        if header:
            version,day=header.groups()
            date=QDate(datetime.strptime(day,"%d.%m.%Y").date())
            current=windows_version(version)
            if previous is not None and current>=previous:
                raise ValueError(f"Проверьте порядок версий возле {version}. Новые выпуски идут первыми.")
            previous=current
            items.append(Release(version,date))
        elif items and line.startswith("### "):
            items[-1].groups.append((line[4:].strip(),[]))
        elif items and items[-1].groups and line.startswith("- "):
            items[-1].groups[-1][1].append(line[2:].strip())
        else:
            raise ValueError(f"Проверьте строку {number} в {path.name}")
    if not items or items[0].version != __version__:
        raise ValueError(f"Первой в {path.name} должна быть версия {__version__}")
    for item in items:
        if not item.groups or any(not points for _,points in item.groups):
            raise ValueError(f"Пустой раздел для версии {item.version}")
    return items


class HistoryDialog(QDialog):
    def __init__(self,parent,items):
        super().__init__(parent)
        self.setWindowTitle(NAME + " · История изменений")
        self.setObjectName("history")
        self.resize(604,min(582,parent.height()-26))
        self.setMinimumSize(450,360)
        layout=box(self,pad=23,gap=15)
        header=row(layout,12)
        label(header,"").setPixmap(parent.windowIcon().pixmap(32,32))
        label(header,"История изменений","historyTitle",weight=1)
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(scroll,1)
        canvas=QWidget()
        canvas.setObjectName("canvas")
        scroll.setWidget(canvas)
        feed=box(canvas,gap=12)
        locale=QLocale(QLocale.Russian,QLocale.Russia)
        for release in items:
            card=panel(feed,pad=19,gap=8)
            heading=row(card,9)
            label(heading,release.version,"heading")
            if release.version==__version__:
                label(heading,"Установлена","currentRelease")
            heading.addStretch()
            label(heading,locale.toString(release.date,"d MMMM yyyy"),"sub")
            for title,points in release.groups:
                card.addSpacing(4)
                label(card,title,"strong",True)
                for text in points:
                    line=row(card,8)
                    label(line,"•","accent").setAlignment(Qt.AlignTop)
                    point=label(line,text,"change",True,1)
                    point.setTextInteractionFlags(Qt.TextSelectableByMouse)
            card.setSizeConstraint(card.SizeConstraint.SetMinimumSize)
        feed.addStretch()
        footer=row(layout)
        if hasattr(parent, "updates"):
            button(footer, "Обновления", self.open_updates, "link")
        footer.addStretch()
        button(footer,"Закрыть",self.accept,"primary").setDefault(True)

    def open_updates(self):
        from PySide6.QtCore import QTimer
        self.accept()
        QTimer.singleShot(0, self.parent().updates.show)

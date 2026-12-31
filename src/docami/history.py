"""История выпусков. Небольшой текстовый формат без HTML и внешних ссылок."""
from dataclasses import dataclass, field
from datetime import datetime
import re

from PySide6.QtCore import QDate, QLocale, Qt
from PySide6.QtWidgets import QDialog, QFrame, QLabel, QPushButton, QScrollArea, QWidget
from . import NAME, __version__, CHANGELOG, windows_version
from .widgets import box, button, icon, label, row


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


class ReleaseCard(QFrame):
    """Первый заголовок выпуска остаётся на виду, подробности создаём при открытии."""

    def __init__(self, release, dark):
        super().__init__()
        self.setObjectName("releaseCard")
        self.release = release
        self.ink = "#cdcdcd" if dark else "#566988"
        self.details = None
        self.body = box(self, pad=2, gap=0)
        self.toggle = QPushButton()
        self.toggle.setObjectName("releaseToggle")
        self.toggle.setCheckable(True)
        self.toggle.setAutoDefault(False)
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.body.addWidget(self.toggle)
        title = release.groups[0][0]
        self.toggle.setAccessibleName(f"{release.version} · {title}")
        heading = box(self.toggle, horizontal=True, gap=12)
        heading.setContentsMargins(13, 8, 12, 8)
        label(heading, release.version, "currentRelease")
        label(heading, title, "releaseTitle", weight=1)
        self.arrow = label(heading, "")
        for item in self.toggle.findChildren(QLabel):
            item.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.toggle.toggled.connect(self.expand)
        self.expand(False)

    def expand(self, opened):
        self.arrow.setPixmap(icon("down" if opened else "right", self.ink).pixmap(19, 19))
        self.toggle.setAccessibleDescription("Свернуть" if opened else "Развернуть")
        if opened and self.details is None:
            self.details = self.create_details()
            self.body.addWidget(self.details)
        if self.details is not None:
            self.details.setVisible(opened)

    def create_details(self):
        details = QWidget()
        content = box(details, gap=7)
        content.setContentsMargins(16, 0, 16, 15)
        locale = QLocale(QLocale.Russian, QLocale.Russia)
        day = locale.toString(self.release.date, "d MMMM yyyy")
        if self.release.version == __version__:
            day += "   ·   Установлена"
        label(content, day, "sub")
        for index, (title, points) in enumerate(self.release.groups):
            if index:
                content.addSpacing(3)
                label(content, title, "strong", True)
            for text in points:
                line = row(content, 8)
                label(line, "•", "accent").setAlignment(Qt.AlignTop)
                point = label(line, text, "change", True, 1)
                point.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return details


class HistoryDialog(QDialog):
    def __init__(self,parent,items):
        super().__init__(parent)
        self.setWindowTitle(NAME + " · История изменений")
        self.setObjectName("history")
        self.resize(660,min(670,parent.height()-26))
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
        feed=box(canvas,gap=9)
        feed.setContentsMargins(0, 0, 7, 0)
        feed.setSizeConstraint(feed.SizeConstraint.SetMinAndMaxSize)
        for index, release in enumerate(items):
            card = ReleaseCard(release, parent.property("dark"))
            feed.addWidget(card)
            card.toggle.setChecked(index == 0)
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

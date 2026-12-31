"""Тема Docami и элементы управления настройками."""
from PySide6.QtCore import Qt, QSize, QEasingCurve, QVariantAnimation, QPropertyAnimation
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QGraphicsOpacityEffect, QLabel,
                               QPushButton, QWidget)
from . import ASSETS, NAME
from .widgets import box, button, icon, label, panel, row, theme


class Switch(QCheckBox):
    """Тумблер с клавиатурным управлением и доступным именем флажка."""

    def __init__(self, layout, caption, enabled, change):
        super().__init__(caption)
        self.setCursor(Qt.PointingHandCursor)
        self.setChecked(enabled)
        self.offset = float(enabled)
        self.motion = QVariantAnimation(self, duration=170)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.motion.valueChanged.connect(self.slide)
        self.toggled.connect(self.animate)
        self.toggled.connect(change)
        layout.addWidget(self)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text())+76, 44)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def animate(self, state):
        self.motion.stop()
        self.motion.setStartValue(self.offset)
        self.motion.setEndValue(float(state))
        self.motion.start()

    def slide(self, offset):
        self.offset = offset
        self.update()

    def paintEvent(self, event):
        dark = self.window().property("dark")
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QColor("#f0f0f0" if dark else "#19243b"))
            p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, self.text())
            x, y = self.width()-48, (self.height()-24)//2
            p.setPen(Qt.NoPen)
            on, off = ("#efefef", "#505050") if dark else ("#4863d6", "#697a92")
            p.setBrush(QColor(on if self.isChecked() else off))
            p.drawRoundedRect(x, y, 44, 24, 12, 12)
            p.setBrush(QColor("#202020") if dark and self.isChecked() else Qt.white)
            p.drawEllipse(x+3+round(self.offset*20), y+3, 18, 18)
            if self.hasFocus():
                p.setPen(QColor("#bdbdbd" if dark else "#809bf8"))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(x-2, y-2, 48, 28, 14, 14)


def preview(dark):
    image = QPixmap(236, 88)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        def rect(x, y, w, h, light, night):
            p.setBrush(QColor(night if dark else light))
            p.drawRoundedRect(x, y, w, h, min(h/2, 5), min(h/2, 5))

        rect(0, 0, 236, 88, "#eef2fa", "#1e1e1e")
        rect(4, 4, 57, 80, "#ffffff", "#252525")
        rect(11, 13, 30, 5, "#405bd0", "#f1f1f1")
        rect(11, 27, 44, 10, "#e0e6ff", "#494949")
        rect(11, 44, 36, 4, "#ccd6e9", "#5c5c5c")
        rect(72, 15, 58, 6, "#637087", "#e8e8e8")
        for x, key in ((72, "compare"), (153, "convert")):
            rect(x, 32, 71, 44, "#ffffff", "#303030")
            icon(key, "#f1f1f1" if dark else "#405bd0").paint(p, x+8, 39, 16, 16)
            rect(x+8, 61, 43, 4, "#ccd6e9", "#5c5c5c")
    return image


class Appearance(QWidget):
    def __init__(self, window):
        super().__init__()
        self.owner = window
        settings = window.settings
        self.hints = QApplication.styleHints()
        self.system = settings.value("theme/system", True, type=bool)
        self.dark = self.system_dark() if self.system else settings.value("theme/dark", False, type=bool)
        self.hints.colorSchemeChanged.connect(self.follow)
        self.cover = None
        layout = box(self)
        card = panel(layout, pad=23, gap=16)
        label(card, "Тема", "heading")
        self.auto = Switch(card, "Использовать тему Windows", self.system, self.sync)
        self.info = label(card, "", "sub", True)
        tiles = row(card, 16)
        self.choices = []
        for dark, name in enumerate(("Светлая", "Тёмная")):
            tile = button(tiles, "", lambda d=bool(dark): self.choose(d), "choice", weight=1)
            tile.setProperty("preview", True)
            tile.setAccessibleName(name)
            tile.setCheckable(True)
            tile.setMinimumSize(250, 162)
            body = box(tile, pad=12)
            sample = label(body, "")
            sample.setAlignment(Qt.AlignCenter)
            sample.setPixmap(preview(dark))
            bottom = row(body)
            picture = label(bottom, "")
            label(bottom, name, "strong", weight=1)
            mark = label(bottom, "", "accent")
            self.choices.append((tile, picture, mark))
        label(card, "При ручном выборе темы синхронизация с Windows отключится.", "sub", True)
        enabled = settings.value("theme/winter", True, type=bool)
        self.winter = Switch(card, "Снег и гирлянда на главной", enabled, self.set_winter)
        window.winter.setVisible(enabled)
        layout.addStretch()

    def set_winter(self, enabled):
        self.owner.settings.setValue("theme/winter", enabled)
        self.owner.winter.setVisible(enabled)

    def system_dark(self):
        return self.hints.colorScheme() == Qt.ColorScheme.Dark

    def follow(self, scheme):
        if self.system:
            self.apply(scheme == Qt.ColorScheme.Dark)

    def sync(self, state):
        self.system = state
        self.owner.settings.setValue("theme/system", state)
        next_dark = self.system_dark() if state else self.dark
        if next_dark != self.dark:
            self.apply(next_dark)
        else:
            self.update_info()
            self.owner.settings.setValue("theme/dark", self.dark)

    def choose(self, dark):
        if self.auto.isChecked():
            self.auto.setChecked(False)
        self.apply(dark)

    def apply(self, dark):
        w = self.owner
        animate = self.dark != dark and w.isVisible()
        if self.cover is not None:
            self.fade.stop()
            self.cover.hide()
            self.cover.deleteLater()
            self.cover = None
        if animate:
            snapshot = w.grab()
        self.dark = dark
        if not self.system:
            w.settings.setValue("theme/dark", dark)
        w.setProperty("dark", dark)
        css = theme()
        if dark:
            css += "\n" + (ASSETS/"dark.qss").read_text(encoding="utf-8")
        app = QApplication.instance()
        if css != app.styleSheet():
            app.setStyleSheet(css)
        accent = "#f1f1f1" if dark else "#405bd0"
        for item in w.findChildren(QPushButton):
            key = item.property("glyph")
            if key:
                item.setIcon(icon(key, accent))
        w.updates.nav.setIcon(icon("download", "#66e4ba" if dark else "#096b4d"))
        w.theme_button.setIcon(icon("sun" if dark else "moon", "#ffd27c" if dark else accent, 22))
        w.expand()
        for item in w.findChildren(QPushButton, "compareToggle"):
            item.indicator(item.isChecked())
        for arrow in w.findChildren(QLabel, "arrow"):
            arrow.setPixmap(icon("arrow", accent).pixmap(20, 20))
        w.theme_button.setIconSize(QSize(22, 22))
        hint = "Включить светлую тему" if dark else "Включить тёмную тему"
        w.theme_button.setToolTip(hint)
        w.theme_button.setAccessibleName(hint)
        self.update_info()
        for i, (tile, picture, mark) in enumerate(self.choices):
            tile.setChecked(i == dark)
            picture.setPixmap(icon("moon" if i else "sun", accent).pixmap(19, 19))
            mark.setText("●" if i == dark else "○")
        if animate:
            self.cover = overlay = QLabel(w)
            overlay.setAttribute(Qt.WA_TransparentForMouseEvents)
            overlay.setPixmap(snapshot)
            overlay.setGeometry(w.rect())
            effect = QGraphicsOpacityEffect(overlay)
            overlay.setGraphicsEffect(effect)
            self.fade = QPropertyAnimation(effect, b"opacity", overlay)
            self.fade.setDuration(280)
            self.fade.setStartValue(1.0)
            self.fade.setEndValue(0.0)
            self.fade.setEasingCurve(QEasingCurve.InOutCubic)
            self.fade.finished.connect(self.end_transition)
            overlay.show()
            self.fade.start()

    def update_info(self):
        self.info.setText(f"{NAME} меняет тему вместе с Windows." if self.system
                          else f"Выбранная тема действует только в {NAME}.")

    def end_transition(self):
        if self.cover is not None:
            self.cover.deleteLater()
            self.cover = None

"""Лёгкая декорация только на главной странице."""
from math import atan2, degrees, sin
from random import Random

from PySide6.QtCore import QElapsedTimer, QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget


def tint(value, alpha):
    color = QColor(value)
    color.setAlpha(round(alpha))
    return color


def snowflake(painter, x, y, radius, color):
    painter.save()
    painter.translate(x, y)
    painter.rotate(x % 60)
    painter.setPen(QPen(color, 1.15, Qt.SolidLine, Qt.RoundCap))
    for _ in range(6):
        painter.drawLine(QPointF(), QPointF(0, -radius))
        for side in (-1, 1):
            painter.drawLine(QPointF(0, -radius*.54), QPointF(side*radius*.25, -radius*.79))
        painter.rotate(60)
    painter.restore()


def garland(painter, width, time, dark):
    palette = ("#ffa338", "#6888ff", "#22b79a", "#ff7855")
    start = max(200, width*.33)
    span = (width+16-start)/2
    bulbs = max(5, int(span/37))
    for j, depth in enumerate((50, 72)):
        x = start + j*span
        path = QPainterPath(QPointF(x, -5))
        path.quadTo(x+span/2, 2*depth-5, x+span, -5)
        painter.setPen(QPen(tint("#96aeed" if dark else "#728ac6", 160), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        for i in range(bulbs):
            a = (i+.5)/bulbs
            color = palette[(i+j*3) % 4]
            # Плавная волна с периодом около восьми секунд, без выключения ламп.
            light = .5 + .5*sin(.78*time + (i+j*bulbs)*1.3)
            painter.save()
            painter.translate(x+a*span, 4*depth*a*(1-a)-5)
            painter.rotate(degrees(atan2(3*depth*(1-2*a), span)))
            halo = QRadialGradient(0, 10, 19)
            halo.setColorAt(0, tint(color, 50+110*light))
            halo.setColorAt(1, tint(color, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(0, 10), 19, 19)
            painter.setBrush(QColor("#687eac"))
            painter.drawRoundedRect(QRectF(-2.2, -1, 4.4, 6), 1, 1)
            painter.setBrush(tint(color, 150+105*light))
            painter.drawEllipse(QRectF(-4.3, 3, 8.6, 12.5))
            painter.setBrush(tint("#fff6e3", 130+105*light))
            painter.drawEllipse(QRectF(-2.2, 5, 2.8, 6))
            painter.restore()


class Winter(QWidget):
    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lower()
        canvas.installEventFilter(self)
        self.setGeometry(canvas.rect())
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.update)
        self.clock = QElapsedTimer()
        rng = Random(31)
        self.flakes = [(rng.random(), rng.random(), rng.uniform(10, 25), rng.uniform(6, 10) if i%5 == 0
                        else rng.uniform(1, 2.4), rng.randint(75, 170)) for i in range(85)]

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.resize(event.size())
        return False

    def showEvent(self, event):
        self.clock.start()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()

    def paintEvent(self, event):
        time = self.clock.elapsed()/1000
        dark = self.window().property("dark")
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            garland(painter, self.width(), time, dark)
            for u, v, speed, size, alpha in self.flakes:
                x = u*self.width() + 8*sin(time*.45 + v*33)
                y = (v*self.height()+time*speed) % (self.height()+20) - 10
                if (y < 132 and x < 198) or (y > self.height()-65 and x < 370):
                    continue
                color = tint("#b9d1ff" if dark else "#769ae5", alpha)
                if size > 5:
                    snowflake(painter, x, y, size, color)
                else:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(color)
                    painter.drawEllipse(QPointF(x, y), size, size)

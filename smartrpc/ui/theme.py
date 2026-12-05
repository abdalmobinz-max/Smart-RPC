"""Dark Discord-inspired stylesheet and custom toggle switch widget."""

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox

DARK_QSS = """
QMainWindow, QWidget#RootWindow {
    background-color: #1e1f22;
    color: #dbdee1;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QFrame#Sidebar {
    background-color: #18191c;
    border-right: 1px solid #2b2d31;
}

QLabel#BrandTitle {
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
}

QLabel#BrandSubtitle {
    color: #949ba4;
    font-size: 11px;
}

QPushButton#NavButton {
    background-color: transparent;
    color: #949ba4;
    border: none;
    border-radius: 8px;
    padding: 10px 14px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#NavButton:hover {
    background-color: #2b2d31;
    color: #dbdee1;
}

QPushButton#NavButton[active="true"] {
    background-color: #5865f2;
    color: #ffffff;
}

QFrame#Card {
    background-color: #2b2d31;
    border: 1px solid #35373c;
    border-radius: 12px;
}

QFrame#PreviewCard {
    background-color: #111214;
    border: 1px solid #2e3035;
    border-radius: 12px;
}

QFrame#BlockedBanner {
    background-color: #362023;
    border: 1px solid #da373c;
    border-radius: 10px;
}

QLabel#SectionTitle {
    color: #ffffff;
    font-size: 16px;
    font-weight: 700;
}

QLabel#CardTitle {
    color: #f2f3f5;
    font-size: 14px;
    font-weight: 700;
}

QLabel#MutedText {
    color: #949ba4;
    font-size: 12px;
}

QLabel#StatusPill {
    border-radius: 10px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 700;
}

QPushButton {
    background-color: #383a40;
    color: #f2f3f5;
    border: 1px solid #45474f;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #454850;
}

QPushButton#PrimaryBtn {
    background-color: #5865f2;
    border: none;
    color: #ffffff;
}

QPushButton#PrimaryBtn:hover {
    background-color: #4752c4;
}

QPushButton#SuccessBtn {
    background-color: #23a55a;
    border: none;
    color: #ffffff;
}

QPushButton#SuccessBtn:hover {
    background-color: #1d8a4b;
}

QPushButton#DangerBtn {
    background-color: #da373c;
    border: none;
    color: #ffffff;
}

QPushButton#DangerBtn:hover {
    background-color: #b82b30;
}

QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox, QPlainTextEdit {
    background-color: #1e1f22;
    color: #f2f3f5;
    border: 1px solid #3f4147;
    border-radius: 7px;
    padding: 6px 10px;
    selection-background-color: #5865f2;
}

QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #5865f2;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

QScrollBar:vertical {
    background: #1e1f22;
    width: 8px;
    margin: 0px;
    border-radius: 4px;
}

QScrollBar::handle:vertical {
    background: #404249;
    min-height: 24px;
    border-radius: 4px;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QListWidget {
    background-color: #1e1f22;
    border: 1px solid #35373c;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 6px 8px;
    border-radius: 5px;
}

QListWidget::item:selected {
    background-color: #404249;
    color: #ffffff;
}
"""


class ToggleSwitch(QCheckBox):
    """Animated pill toggle switch matching Discord dark UI."""

    def __init__(
        self,
        parent=None,
        active_color: str = "#23a55a",
        inactive_color: str = "#4e5058",
    ):
        super().__init__(parent)
        self._active_color = QColor(active_color)
        self._inactive_color = QColor(inactive_color)
        self._thumb_pos = 1.0 if self.isChecked() else 0.0
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"thumb_pos", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._on_toggled)

    def _get_thumb_pos(self) -> float:
        return self._thumb_pos

    def _set_thumb_pos(self, value: float) -> None:
        self._thumb_pos = value
        self.update()

    thumb_pos = Property(float, _get_thumb_pos, _set_thumb_pos)

    def _on_toggled(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._thumb_pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._anim.stop()
        self._thumb_pos = 1.0 if checked else 0.0
        self.update()

    def hitButton(self, pos) -> bool:
        return self.contentsRect().contains(pos)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        t = self._thumb_pos
        c1, c2 = self._inactive_color, self._active_color
        track_color = QColor(
            int(c1.red() + (c2.red() - c1.red()) * t),
            int(c1.green() + (c2.green() - c1.green()) * t),
            int(c1.blue() + (c2.blue() - c1.blue()) * t),
        )
        if not self.isEnabled():
            track_color.setAlpha(120)

        p.setPen(Qt.NoPen)
        p.setBrush(track_color)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)

        margin = 3.0
        diameter = h - 2 * margin
        x = margin + t * (w - diameter - 2 * margin)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x, margin, diameter, diameter))
        p.end()

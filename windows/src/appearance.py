"""Visual components for the catalog window."""
from functools import lru_cache

from PySide2.QtCore import Qt, QRectF, QSize, QMimeDatabase
from PySide2.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QConicalGradient
from PySide2.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QStyle, QStyledItemDelegate


def disc(size):
    image = QPixmap(size * 2, size * 2)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(size / 50, size / 50)
    gradient = QConicalGradient(50, 50, 42)
    for position, color in [(0, "#47ebcf"), (.24, "#5f91ff"), (.5, "#c9b8ff"),
                            (.72, "#69d5ff"), (.88, "#edfffe"), (1, "#47ebcf")]:
        gradient.setColorAt(position, QColor(color))
    painter.setPen(Qt.NoPen)
    painter.setBrush(gradient)
    painter.drawEllipse(QRectF(3, 3, 94, 94))
    painter.setBrush(QColor("#12233c"))
    painter.drawEllipse(QRectF(33, 33, 34, 34))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 155), 2))
    for inset in (9, 28, 39):
        painter.drawEllipse(QRectF(inset, inset, 100 - 2 * inset, 100 - 2 * inset))
    painter.end()
    image.setDevicePixelRatio(2)
    return image


@lru_cache(maxsize=128)
def icon(name, color=None):
    source = QIcon.fromTheme(name)
    if source.isNull():
        fallback = {
            "folder": QStyle.SP_DirIcon, "folder-open": QStyle.SP_DirOpenIcon,
            "folder-new": QStyle.SP_FileDialogNewFolder, "folder-move": QStyle.SP_DirIcon,
            "go-up": QStyle.SP_ArrowUp, "go-next": QStyle.SP_ArrowRight,
            "go-previous": QStyle.SP_ArrowLeft, "view-refresh": QStyle.SP_BrowserReload,
            "text-x-generic": QStyle.SP_FileIcon,
        }.get(name)
        if fallback is not None:
            source = QApplication.style().standardIcon(fallback)
    if not color or source.isNull():
        return source
    image = source.pixmap(QSize(22, 22))
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor(color))
    painter.end()
    return QIcon(image)


def file_icon(name):
    mime = QMimeDatabase().mimeTypeForFile(name, QMimeDatabase.MatchExtension)
    return QIcon.fromTheme(mime.iconName(), QIcon.fromTheme(mime.genericIconName(), icon("text-x-generic")))


def metric_icon(symbol, color):
    image = QPixmap(48, 48)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(color, 4, Qt.SolidLine, Qt.RoundCap))
    if symbol == "count":
        painter.drawEllipse(5, 5, 38, 38)
        painter.drawEllipse(19, 19, 10, 10)
        painter.drawArc(12, 12, 24, 24, 95 * 16, 65 * 16)
    elif symbol == "indexed_size":
        for y in (7, 20, 33):
            painter.drawRoundedRect(6, y, 36, 8, 3, 3)
    elif symbol == "capacity":
        painter.drawRoundedRect(5, 7, 38, 34, 6, 6)
        painter.drawLine(6, 25, 42, 25)
        painter.drawLine(13, 33, 17, 33)
        painter.drawPoint(34, 33)
    else:
        painter.drawArc(5, 9, 34, 34, 90 * 16, 270 * 16)
        painter.drawLine(22, 9, 22, 26)
        painter.drawLine(22, 26, 39, 26)
        painter.drawPie(11, 3, 34, 34, 0, 90 * 16)
    painter.end()
    image.setDevicePixelRatio(2)
    return image


class Metric(QFrame):
    def __init__(self, title, symbol, color):
        super().__init__()
        self.setObjectName("metric")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        self.badge = badge = QLabel()
        badge.setFixedSize(38, 38)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: rgba({color.red()},{color.green()},{color.blue()},32); border-radius: 12px")
        badge.setPixmap(metric_icon(symbol, color))
        row.addWidget(badge)
        details = QVBoxLayout()
        details.setSpacing(3)
        caption = QLabel(title)
        caption.setObjectName("secondary")
        details.addWidget(caption)
        self.value = QLabel("—")
        self.value.setStyleSheet("font-size: 17px; font-weight: 650")
        details.addWidget(self.value)
        row.addLayout(details, 1)


    def resizeEvent(self, event):
        self.badge.setVisible(event.size().width() >= 185)
        super().resizeEvent(event)


class SpaceDelegate(QStyledItemDelegate):
    """Show remaining space below the number in the media table."""
    ratio_role = Qt.UserRole + 5

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        ratio = index.data(self.ratio_role)
        if ratio is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        rect = QRectF(option.rect).adjusted(10, 0, -14, -5)
        rect.setHeight(5)
        rect.moveBottom(option.rect.bottom() - 5)
        free_width = rect.width() * max(0, min(1, ratio))
        painter.setBrush(QColor("#ff4040" if free_width == 0 else "#22cf71"))
        painter.drawRoundedRect(rect, 2.5, 2.5)
        if 0 < free_width < rect.width():
            used = rect.adjusted(0, 0, -free_width, 0)
            painter.setClipRect(used, Qt.IntersectClip)
            painter.setBrush(QColor("#ff4040"))
            painter.drawRoundedRect(rect, 2.5, 2.5)
        painter.restore()


def style():
    dark = QApplication.palette().window().color().lightness() < 128
    bg, surface, ink, muted, border, hover, selected, accent = (
        ("#141e2c", "#1d2a3c", "#eef4fe", "#acc0d6", "#344459", "#263951", "#214a58", "#53dfc8")
        if dark else
        ("#f3f6fb", "#ffffff", "#1a2c45", "#556981", "#dce4ef", "#eff5fc", "#d2f4ee", "#087c72")
    )
    return f"""
    QWidget#workspace, QStatusBar {{background:{bg};color:{ink};}}
    #workspace QLabel {{color:{ink};}}
    #workspace QLabel#secondary, #workspace QLabel#path {{color:{muted};font-size:13px;}}
    #workspace QLabel#path {{font-weight:550;}}
    QSplitter::handle {{background:{border};width:1px;}}
    #workspace QFrame#metric, #workspace QTreeWidget, #workspace QWidget#empty {{
        background:{surface};border:1px solid {border};border-radius:12px;}}
    #workspace QTreeWidget {{color:{ink};alternate-background-color:{surface};outline:none;padding:3px;}}
    #workspace QTreeWidget::item {{height:40px;padding:0 6px;border-bottom:1px solid {bg};}}
    #workspace QTreeWidget::item:hover {{background:{hover};}}
    #workspace QTreeWidget::item:selected {{background:{selected};color:{ink};}}
    #workspace QHeaderView {{background:{surface};}}
    #workspace QHeaderView::section {{background:{surface};color:{muted};font-weight:600;
        border:none;border-bottom:1px solid {border};padding:10px 4px;}}
    #workspace QHeaderView::section:hover {{color:{accent};background:{hover};}}
    #workspace QPushButton, #workspace QComboBox, #workspace QLineEdit {{
        color:{ink};background:{surface};border:1px solid {border};border-radius:8px;
        min-height:26px;padding:5px 10px;}}
    #workspace QLineEdit {{padding:8px 12px;selection-background-color:#137f78;selection-color:white;}}
    #workspace QPushButton:hover, #workspace QComboBox:hover {{background:{hover};border-color:{accent};}}
    #workspace QPushButton:pressed {{background:{selected};}}
    #workspace QPushButton:disabled {{color:{muted};background:{bg};border-color:{border};}}
    #workspace QLineEdit:focus, #workspace QComboBox:focus, #workspace QPushButton:focus {{
        border:2px solid {accent};}}
    #sidebar {{background:#12233c;}}
    #sidebar QLabel {{color:#f4f9ff;}}
    #sidebar QTreeWidget {{background:transparent;color:#d9e6f6;border:none;outline:none;}}
    #sidebar QTreeWidget::branch:selected {{background:#12233c;}}
    #sidebar QTreeWidget::item {{height:38px;padding:0 5px;border-radius:7px;}}
    #sidebar QTreeWidget::item:hover {{background:#213857;}}
    #sidebar QTreeWidget::item:selected {{background:#254961;color:#91f5e6;font-weight:600;}}
    #sidebar QPushButton {{background:#203754;color:#edf5ff;border:1px solid #355070;
        border-radius:8px;padding:10px;font-weight:600;}}
    #sidebar QPushButton:hover {{background:#2b496d;}}
    #sidebar QPushButton:disabled {{color:#91a4be;background:#192c46;border-color:#283d58;}}
    #sidebar QPushButton#primary {{color:#0b3038;background:#59dfc7;border:none;padding:13px;}}
    #sidebar QPushButton#primary:hover {{background:#82f0d9;}}
    #sidebar QPushButton#primary:pressed {{background:#3bc5ad;}}
    #sidebar QPushButton#primary:disabled {{background:#718e9a;}}
    #workspace QScrollBar:vertical {{width:10px;background:transparent;}}
    #workspace QScrollBar:horizontal {{height:10px;background:transparent;}}
    #workspace QScrollBar::handle {{background:{border};border-radius:4px;min-width:28px;min-height:28px;}}
    #workspace QScrollBar::handle:hover {{background:{muted};}}
    #workspace QScrollBar::add-line, #workspace QScrollBar::sub-line {{height:0;width:0;}}
    #workspace QScrollBar::add-page, #workspace QScrollBar::sub-page {{background:transparent;}}
    QStatusBar::item {{border:0;}}
    QProgressBar {{border:1px solid {border};background:{surface};color:{ink};border-radius:6px;text-align:center;}}
    QProgressBar::chunk {{background:#37c3ad;border-radius:5px;}}
    """


@lru_cache(maxsize=4)
def media_icon(online, sidebar):
    """Keep the status dot visible even when Qt highlights a selected row."""
    image = QPixmap(48, 48)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    color = QColor("#91c4ef" if sidebar else "#5589dc")
    painter.setPen(QPen(color, 3))
    painter.drawRoundedRect(5, 4, 31, 38, 5, 5)
    painter.drawEllipse(12, 10, 17, 17)
    painter.drawLine(10, 35, 19, 35)
    painter.setPen(QPen(QColor("#12233c" if sidebar else "#ffffff"), 3))
    painter.setBrush(QColor("#22cf71" if online else "#ff4040"))
    painter.drawEllipse(25, 25, 21, 21)
    painter.end()
    image.setDevicePixelRatio(2)
    result = QIcon(image)
    result.addPixmap(image, QIcon.Selected)
    return result

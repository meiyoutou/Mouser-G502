"""Small screenshot interaction helpers. No OCR/model or background service."""
from functools import lru_cache
from statistics import median

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QPixmap


@lru_cache(maxsize=64)
def tool_cursor(tool, density=1.0):
    if tool == "select":
        return QCursor(Qt.CursorShape.ArrowCursor)
    if tool == "hand":
        return QCursor(Qt.CursorShape.OpenHandCursor)
    if tool == "text":
        return QCursor(Qt.CursorShape.IBeamCursor)
    if tool == "crop":
        return QCursor(Qt.CursorShape.CrossCursor)
    from ui.screenshot_toolbar import _draw_icon
    density = max(1., min(3., density))
    pix = QPixmap(round(36*density), round(36*density))
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(density, density)
    # A black/white precision point stays visible on light and dark screenshots.
    for color, width in (("white", 3), ("#111827", 1)):
        painter.setPen(QPen(QColor(color), width))
        painter.drawLine(1, 7, 13, 7)
        painter.drawLine(7, 1, 7, 13)
    painter.translate(13, 13)
    painter.scale(.8, .8)
    painter.fillRect(1, 1, 22, 22, QColor(255, 255, 255, 220))
    _draw_icon(painter, tool, "#111827")
    painter.end()
    pix.setDevicePixelRatio(density)
    return QCursor(pix, 7, 7)


def estimate_font_size(image, point, fallback=28, layer=None):
    """Estimate visual pixel size, not the original font's point size.

    Reuse existing glyph geometry first; otherwise inspect at most 180x80
    pixels around the click. Low-confidence/photo regions use the last size.
    """
    x, y = round(point.x()), round(point.y())
    boxes = getattr(layer, "boxes", ())
    near = [b.height() for b in boxes
            if abs(b.center().x()-x) < 100 and abs(b.center().y()-y) < 45
            and 5 <= b.height() <= 100]
    if near:
        return max(8, min(144, round(median(near)*1.15)))
    patch = image.copy(QRect(x-90, y-40, 180, 80).intersected(image.rect()))
    if patch.width() < 12 or patch.height() < 12:
        return fallback
    patch = patch.convertToFormat(QImage.Format.Format_Grayscale8)
    data, stride = bytes(patch.constBits()), patch.bytesPerLine()
    values = [data[row*stride+col] for row in range(patch.height())
              for col in range(patch.width())]
    background = median(values)
    # Require a mainly uniform background; avoid "estimating" from photographs.
    if sum(abs(v-background) < 18 for v in values) < len(values)*.62:
        return fallback
    rows = []
    for row in range(patch.height()):
        count = sum(abs(data[row*stride+col]-background) > 65
                    for col in range(patch.width()))
        rows.append(2 <= count <= patch.width()*.55)
    runs, start = [], None
    for row, ink in enumerate([*rows, False]):
        if ink and start is None:
            start = row
        elif not ink and start is not None:
            if 5 <= row-start <= 65 and start > 0 and row < patch.height():
                runs.append(row-start)
            start = None
    if not runs:
        return fallback
    size = median(runs)
    consistent = [h for h in runs if abs(h-size) <= max(2, size*.25)]
    return max(8, min(144, round(median(consistent)*1.25))) if consistent else fallback

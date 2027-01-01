"""Conversation row drawing and pointer handling for the Matched list."""
from datetime import datetime, timedelta

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QListWidget, QStyledItemDelegate

from theme import colors


def local_time(date):
    if not date:
        return ''
    local = date.astimezone()
    today = datetime.now().date()
    if local.date() == today:
        return local.strftime('%H:%M')
    if local.date() == today - timedelta(days=1):
        return 'Yesterday'
    return local.strftime('%b %d' if local.year == today.year else '%b %d, %Y')


class ConversationList(QListWidget):
    clicked_part = Signal(object, bool)
    avatar_size = 42

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if (event.button() != Qt.MouseButton.LeftButton or
                event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            return
        item = self.itemAt(event.position().toPoint())
        if item and len(self.selectedItems()) == 1:
            x = event.position().x() - self.visualItemRect(item).left()
            self.clicked_part.emit(item.uid, 11 <= x < 11 + self.avatar_size)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport().update()


class ConversationDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view.list)
        self.view = view

    def sizeHint(self, option, index):
        return QSize(245, max(66, QFontMetrics(option.font).height() * 2 + 20))

    def paint(self, painter, option, index):
        widget = self.view.list
        item = widget.item(index.row())
        row = self.view.visible_row(item.uid)
        c = colors(widget.window().controller.qt)
        area = option.rect.adjusted(3, 2, -3, -2)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if item.isSelected() or area.contains(widget.viewport().mapFromGlobal(widget.cursor().pos())):
            painter.setPen(QColor(c['accent']) if item.isSelected() and widget.hasFocus()
                           and widget.currentItem() is item else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c['selected' if item.isSelected() else 'bg']))
            painter.drawRoundedRect(area.adjusted(0, 0, -1, -1), 8, 8)
        size = widget.avatar_size
        painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRect(option.rect.left()+11, area.center().y()-size//2, size, size),
                           self.view.photos.icon(row))

        def line(text, x, y, width, font, color, align=Qt.AlignmentFlag.AlignLeft):
            painter.setFont(font)
            metrics = painter.fontMetrics()
            painter.setPen(QColor(color))
            painter.drawText(QRect(x, y, width, metrics.height()), int(align | Qt.AlignmentFlag.AlignVCenter) | int(Qt.TextFlag.TextSingleLine),
                             metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, width)))

        normal = QFont(option.font)
        bold = QFont(normal)
        bold.setWeight(QFont.Weight.DemiBold)
        small = QFont(normal)
        small.setPointSize(max(normal.pointSize() - 1, 8))
        meta = QFontMetrics(small)
        time = local_time(row.date)
        status = row.status
        status_color = dict(Blocked='danger', Filtered='amber', Muted='amber',
                            Unblocked='green').get(status, 'accent')
        width = max(meta.horizontalAdvance(time), meta.horizontalAdvance(status) + 16)
        right = area.right() - 9 - width
        left = option.rect.left() + size + 21
        height = QFontMetrics(normal).height()
        top = area.center().y() - height - 2
        lower = area.center().y() + 3
        line(row.name, left, top, right-left-7, bold, c['ink'])
        line(' '.join(row.snippet.split()), left, lower, right-left-7, normal, c['muted'])
        line(time, right, top, width, small, c['muted'], Qt.AlignmentFlag.AlignRight)
        badge_width = meta.horizontalAdvance(status) + 16
        badge_x = right + width - badge_width
        tint = QColor(c[status_color])
        tint.setAlpha(34)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(QRect(badge_x, lower-2, badge_width, meta.height()+4), 8, 8)
        line(status, badge_x, lower, badge_width, small, c[status_color], Qt.AlignmentFlag.AlignHCenter)
        painter.restore()

"""Shared Qt appearance for Quiet Inbox."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QLabel, QPushButton


def colors(app):
    dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return (dict(bg='#191824', panel='#232132', ink='#f2effa', muted='#bcb5cf',
                 line='#403b52', soft='#302942', selected='#3e325a', accent='#c3afff',
                 danger='#ffabbb', green='#9fdfbb', amber='#ffd891') if dark else
            dict(bg='#f5f3fa', panel='#ffffff', ink='#211a36', muted='#655d76',
                 line='#e1dcec', soft='#f0ebfa', selected='#ebe2fc', accent='#55359d',
                 danger='#9e2344', green='#176447', amber='#805419'))


def apply(app):
    c = colors(app)
    palette = QPalette()
    for role, key in [('Window', 'bg'), ('Base', 'panel'), ('AlternateBase', 'bg'),
                      ('WindowText', 'ink'), ('Text', 'ink'), ('ButtonText', 'ink'),
                      ('Button', 'soft'), ('Highlight', 'selected'), ('HighlightedText', 'ink'),
                      ('Link', 'accent'), ('PlaceholderText', 'muted')]:
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(c[key]))
    app.setPalette(palette)
    app.setStyleSheet("""
        QLabel[role="muted"] { color: %(muted)s; }
        QLabel[role="connected"] { color: %(green)s; font-weight: 600; }
        QWidget#updateBanner { background: %(soft)s; border: 1px solid %(line)s; border-radius: 10px; }
        QLabel[role="problem"] { color: %(danger)s; }
        QWidget#surface { background: %(panel)s; border: 1px solid %(line)s; border-radius: 12px; }
        QPushButton { background: %(soft)s; color: %(accent)s; border: 1px solid transparent;
                      border-radius: 8px; padding: 7px 12px; font-weight: 600; }
        QPushButton:hover { background: %(selected)s; }
        QPushButton:focus, QLineEdit:focus, QComboBox:focus { border: 1px solid %(accent)s; }
        QPushButton[role="primary"], QPushButton[role="mode"]:checked {
            background: #593bae; color: white; }
        QPushButton[role="mode"], QPushButton[role="icon"] { padding: 6px 9px; }
        QPushButton[role="danger"] { color: %(danger)s; }
        QPushButton:disabled { color: %(muted)s; }
        QLineEdit, QComboBox { background: %(panel)s; color: %(ink)s;
            border: 1px solid %(line)s; border-radius: 8px; padding: 7px 10px; }
        QListWidget, QTextEdit { background: %(panel)s; border: 0; }
        QSplitter::handle { background: %(bg)s; }
        QSplitter::handle:hover { background: %(line)s; }
        QMenu { background: %(panel)s; border: 1px solid %(line)s; padding: 4px; }
        QMenu::item { padding: 7px 18px; }
        QMenu::item:selected { background: %(selected)s; color: %(ink)s; }
        QMenu::item:disabled { color: %(muted)s; }
    """ % c)


def label(text='', size=None, *, bold=False, role=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if size is not None or bold:
        font = QFont(widget.font())
        if size is not None:
            font.setPointSize(size)
        if bold:
            font.setWeight(QFont.Weight.DemiBold)
        widget.setFont(font)
    if role:
        widget.setProperty('role', role)
    return widget


def button(text, action, role=None, hint=None):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(action)
    if role:
        widget.setProperty('role', role)
    if hint:
        widget.setToolTip(hint)
        widget.setAccessibleName(hint if role == 'icon' else text)
    return widget

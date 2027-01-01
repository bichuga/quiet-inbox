"""Quiet Inbox dialogs styled with the active Qt theme."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from theme import button, label


def _prompt(title, message, *, parent, accept, cancel=None, show=None, caution=False):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(370)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(12)
    layout.addWidget(label(title, 15, bold=True))
    body = label(message, wrap=True)
    body.setMaximumWidth(430)
    layout.addWidget(body)
    field = None
    if show is not None:
        field = QLineEdit()
        if show:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setAccessibleName(title)
        field.returnPressed.connect(dialog.accept)
        layout.addWidget(field)
    actions = QHBoxLayout()
    actions.addStretch()
    dismiss = button(cancel, dialog.reject) if cancel else None
    if dismiss:
        actions.addWidget(dismiss)
    ok = button(accept, dialog.accept, 'danger' if caution else 'primary')
    actions.addWidget(ok)
    layout.addLayout(actions)
    focus = field or dismiss or ok
    focus.setFocus(Qt.FocusReason.OtherFocusReason)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return field.text() if field else True


def askyesno(title, message, *, parent, default='no', icon=None, accept='Continue', cancel='Cancel'):
    return bool(_prompt(title, message, parent=parent, accept=accept, cancel=cancel,
                        caution=icon == 'warning'))


def showinfo(title, message, *, parent):
    _prompt(title, message, parent=parent, accept='OK')


showwarning = showerror = showinfo


def askstring(title, message, *, parent, show=''):
    return _prompt(title, message, parent=parent, accept='Continue', cancel='Cancel', show=show)

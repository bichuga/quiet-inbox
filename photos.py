"""In-memory Telegram profile pictures. No message attachments or file downloads."""
import asyncio
from io import BytesIO
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QWidget, QVBoxLayout

from PIL import Image, ImageDraw, ImageFont, ImageOps
from telethon import types


def photo_key(user):
    if isinstance(user.photo, types.UserProfilePhoto) and not user.deleted:
        return user.id, user.photo.photo_id
    return None


def initials(row, size):
    colors = ('#5142bc', '#087657', '#9f325d', '#24628c', '#935129')
    icon = Image.new('RGB', (size, size), colors[row.user.id % len(colors)])
    letters = ''.join(w[0] for w in row.name.split() if w[0].isalnum())[:2].upper()
    try:
        font = ImageFont.truetype('segoeuib.ttf', int(size * .39))
    except OSError:
        font = ImageFont.load_default(size=int(size * .39))
    ImageDraw.Draw(icon).text((size/2, size/2), letters or '?', font=font, anchor='mm', fill='white')
    return icon


def pixmap(image):
    data = image.convert('RGBA').tobytes()
    return QPixmap.fromImage(QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888))


def thumbnail(image, size):
    image = ImageOps.fit(image, (size, size), Image.Resampling.LANCZOS)
    mask = Image.new('L', (size*4, size*4))
    ImageDraw.Draw(mask).ellipse((0, 0, size*4-1, size*4-1), fill=255)
    image.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    return pixmap(image)


async def download(client, user, big):
    if not photo_key(user):
        return None
    data = await asyncio.wait_for(
        client.download_profile_photo(user, file=bytes, download_big=big), 12)
    if not data or len(data) > 12 * 1024 * 1024:
        return None
    with Image.open(BytesIO(data), formats=['JPEG', 'PNG', 'WEBP']) as image:
        if image.width * image.height > 16000000:
            return None
        return ImageOps.exif_transpose(image).convert('RGB')


class PhotoCanvas(QWidget):
    def __init__(self, photos, *, fullscreen=False, preview=False):
        super().__init__()
        self.photos, self.fullscreen, self.preview = photos, fullscreen, preview
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Profile photo')
        self.setToolTip('Click to enlarge' if preview else
                        'Click to close · Double-click for full screen · Left or Right to browse')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.click = QTimer(self)
        self.click.setSingleShot(True)
        self.click.timeout.connect(self.leave)
        self.skip_release = False
        self.large = None
        self.source = None
        self.message = ''
        if preview:
            self.square_resize = QTimer(self)
            self.square_resize.setSingleShot(True)
            self.square_resize.timeout.connect(lambda: self.setFixedHeight(self.width()))

    def leave(self):
        if self.preview:
            self.photos.toggle(self.photos.view.active)
        elif self.fullscreen:
            self.window().close()
        else:
            self.photos.close()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.skip_release:
                self.skip_release = False
            elif self.preview:
                self.leave()
            else:
                self.click.start(QApplication.doubleClickInterval())

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.click.stop()
            self.skip_release = True
            if self.fullscreen:
                self.leave()
            else:
                self.photos.fullscreen()

    def keyPressEvent(self, event):
        if self.preview and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.leave()
        elif self.preview:
            super().keyPressEvent(event)
        elif event.key() == Qt.Key.Key_Escape:
            self.leave()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.photos.browse(1 if event.key() == Qt.Key.Key_Right else -1)
        elif event.key() == Qt.Key.Key_F11:
            if self.fullscreen:
                self.leave()
            else:
                self.photos.fullscreen()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), QColor('#15121d') if self.fullscreen else palette.window())
        if self.source:
            if self.large is None:
                self.large = self.source.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((self.width() - self.large.width()) // 2,
                               (self.height() - self.large.height()) // 2, self.large)
        else:
            painter.setPen(QColor('white') if self.fullscreen else palette.windowText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)

    def resizeEvent(self, event):
        self.large = None
        if self.preview and self.minimumHeight() != self.width():
            self.square_resize.start(0)
        super().resizeEvent(event)

    def set_photo(self, source, message):
        if self.preview and source and source.width() != source.height():
            side = min(source.width(), source.height())
            source = source.copy((source.width() - side) // 2, (source.height() - side) // 2, side, side)
        self.source, self.message, self.large = source, message, None
        self.update()


class Photos:
    def __init__(self, review):
        self.view = review
        self.icons = {}
        self.tasks = set()
        self.requested = set()
        self.queue = asyncio.Semaphore(3)
        self.viewer = self.large_task = self.original = self.dialog = None
        self.preview_task = self.preview_key = self.preview_image = None
        self.timer = QTimer(review.app.box)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.visible)

    def key(self, row):
        if row.saved_id is not None and row.has_photo:
            return ('saved', row.saved_id)
        return photo_key(row.user)

    async def image(self, row, big):
        if row.saved_id is not None and row.has_photo:
            return await asyncio.to_thread(self.view.app.saved_chats.image, row.saved_id)
        return await download(self.view.client, row.user, big)

    def icon(self, row):
        uid = row.user.id
        key = self.key(row)
        cached = self.icons.get(uid)
        if not cached or cached[0] != key:
            self.icons[uid] = (key, thumbnail(initials(row, 128), 128))
        return self.icons[uid][1]

    def schedule(self):
        if not self.timer.isActive() and not self.view.app.stopping:
            self.timer.start(20)

    def visible(self):
        widget = self.view.list
        if self.view.app.stopping or not widget.isVisible():
            return
        height = widget.viewport().height()
        for y in range(0, height, 24):
            item = widget.itemAt(15, y)
            row = self.view.visible_row(item.uid) if item else None
            if not row:
                continue
            key = self.key(row)
            if key and key not in self.requested:
                self.requested.add(key)
                task = asyncio.create_task(self.load(row, key))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def load(self, row, key):
        try:
            async with self.queue:
                item = self.view.items.get(row.user.id)
                if (not item or item.isHidden() or
                        not self.view.list.viewport().rect().intersects(self.view.list.visualItemRect(item))):
                    self.requested.discard(key)
                    return
                image = await self.image(row, False)
            if image and not self.view.app.stopping and self.key(row) == key:
                self.icons[row.user.id] = (key, thumbnail(image, 128))
                self.view.list.viewport().update()
        except Exception:
            # A private, expired or invalid photo leaves the initials intact.
            return

    def clear_preview(self):
        if self.preview_task:
            self.preview_task.cancel()
            self.preview_task = None
        self.preview_key = self.preview_image = None
        preview = self.view.photo_preview
        preview.set_photo(None, '')
        preview.hide()

    def show_preview(self, row):
        key = self.key(row)
        if self.preview_key == key:
            return
        self.clear_preview()
        if key:
            self.preview_key = key
            self.preview_task = asyncio.create_task(self.load_preview(row, key))

    async def load_preview(self, row, key):
        try:
            image = await self.image(row, True)
        except Exception:
            return
        if (image and not self.view.app.stopping and row is self.view.active
                and self.preview_key == key):
            self.preview_image = image
            preview = self.view.photo_preview
            preview.set_photo(pixmap(image), '')
            preview.setVisible(self.viewer is None)

    def toggle(self, row):
        if not row or self.view.app.stopping:
            return
        if row is self.view.active and self.viewer is not None:
            self.close()
        elif self.key(row):
            if self.view.active is not row:
                self.view.history(row)
            self.open(row)

    def open(self, row):
        self.viewer = self.view.photo_canvas
        self.view.photo_preview.hide()
        self.view.panel.setCurrentWidget(self.viewer)
        self.viewer.setFocus()
        self.display(None, 'Loading photo…')
        self.view.view_photo.setText('Back to chat')
        self.view.buttons()
        self.large_task = asyncio.create_task(self.expand(row))

    async def expand(self, row):
        try:
            if self.preview_task and self.preview_key == self.key(row):
                await asyncio.shield(self.preview_task)
                image = self.preview_image
            else:
                image = await self.image(row, True)
        except Exception:
            image = None
        if self.viewer is not None and row is self.view.active and not self.view.app.stopping:
            self.original = image
            self.display(pixmap(image) if image else None, 'Photo unavailable')

    def display(self, source, message):
        self.viewer.set_photo(source, message)
        if self.dialog:
            self.dialog.canvas.set_photo(source, message)

    def fullscreen(self):
        if self.dialog or not self.viewer:
            return
        dialog = self.dialog = QDialog(self.view.app.root)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle('Profile photo')
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        dialog.canvas = PhotoCanvas(self, fullscreen=True)
        layout.addWidget(dialog.canvas)
        dialog.canvas.set_photo(self.viewer.source, self.viewer.message)
        dialog.finished.connect(self.leave_fullscreen)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.showFullScreen()
        dialog.canvas.setFocus()

    def leave_fullscreen(self):
        self.dialog = None
        if self.viewer:
            self.viewer.setFocus()

    def browse(self, direction):
        row = self.view.adjacent_photo(direction)
        if row is None:
            return
        dialog, self.dialog = self.dialog, None
        self.view.select_sender(row.user.id)
        self.open(row)
        self.dialog = dialog
        if dialog:
            dialog.canvas.set_photo(self.viewer.source, self.viewer.message)
            dialog.canvas.setFocus()

    def close(self):
        if self.dialog:
            self.dialog.close()
        if self.large_task:
            self.large_task.cancel()
            self.large_task = None
        if self.viewer is not None:
            self.viewer.click.stop()
            self.viewer.set_photo(None, '')
            self.viewer = None
            self.view.panel.setCurrentWidget(self.view.chat_scroll)
            self.view.photo_preview.setVisible(self.view.photo_preview.source is not None)
            self.view.view_photo.setText('View photo')
        self.original = None

    def clear(self):
        self.close()
        self.timer.stop()
        for task in self.tasks:
            task.cancel()
        self.requested.clear()
        self.icons.clear()

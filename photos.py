"""In-memory Telegram profile pictures. No message attachments or file downloads."""
import asyncio
from io import BytesIO
import tkinter as tk

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk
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


def thumbnail(image, size, master):
    image = ImageOps.fit(image, (size, size), Image.Resampling.LANCZOS)
    mask = Image.new('L', (size*4, size*4))
    ImageDraw.Draw(mask).ellipse((0, 0, size*4-1, size*4-1), fill=255)
    image.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    return ImageTk.PhotoImage(image, master=master)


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


class Photos:
    def __init__(self, review):
        self.view = review
        self.root = review.app.root
        self.size = review.px(31)
        self.icons = {}
        self.tasks = set()
        self.requested = set()
        self.queue = asyncio.Semaphore(3)
        self.viewer = self.large_task = self.pending = None
        self.original = self.large = self.render_pending = self.render_size = None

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
        if uid not in self.icons:
            self.icons[uid] = thumbnail(initials(row, self.size * 3), self.size, self.root)
        return self.icons[uid]

    def schedule(self):
        if self.pending is None and not self.view.app.stopping:
            self.pending = self.root.after_idle(self.visible)

    def visible(self):
        self.pending = None
        tree = self.view.list
        if self.view.app.stopping or not tree.winfo_ismapped():
            return
        for y in range(0, tree.winfo_height(), max(1, self.size // 2)):
            uid = tree.identify_row(y)
            if not uid:
                continue
            row = self.view.rows[self.view.tab].get(int(uid))
            key = self.key(row) if row else None
            if key and key not in self.requested:
                self.requested.add(key)
                task = asyncio.create_task(self.load(row, key))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def load(self, row, key):
        uid = str(row.user.id)
        try:
            async with self.queue:
                if not self.view.list.bbox(uid):
                    self.requested.discard(key)
                    return
                image = await self.image(row, False)
            if image and not self.view.app.stopping and self.view.rows[self.view.tab].get(row.user.id) is row:
                self.icons[row.user.id] = thumbnail(image, self.size, self.root)
                self.view.list.item(uid, image=self.icons[row.user.id])
        except Exception:
            # A private, expired or invalid photo leaves the initials intact.
            return

    def toggle(self, row):
        if not row or self.view.app.stopping:
            return
        if row is self.view.active and self.viewer is not None:
            self.close()
            return
        if self.view.active is not row:
            self.view.history(row)
        if not self.key(row):
            return
        self.view.view_photo.configure(text='Back to chat')
        self.view.older.configure(state='disabled')
        self.viewer = tk.Button(self.view.panel, command=self.close, relief='flat', highlightthickness=0,
                                text='Loading photo…', bg='#f4f5fb', activebackground='#f4f5fb',
                               fg='#171833', font=self.view.font(15), cursor='hand2', bd=0)
        self.viewer.place(x=0, y=0, relwidth=1, relheight=1)
        self.root.bind('<Escape>', lambda event: self.close())
        self.large_task = asyncio.create_task(self.expand(row, self.viewer))

    async def expand(self, row, label):
        try:
            image = await self.image(row, True)
        except Exception:
            image = None
        if label is not self.viewer or row is not self.view.active or self.view.app.stopping:
            return
        if image is None:
            label.configure(text='Photo unavailable. Click to return to chat.')
            return
        self.original = image
        self.render()

    def resize(self, _event):
        if self.original is not None and self.render_pending is None:
            self.render_pending = self.root.after(40, self.render)

    def render(self):
        self.render_pending = None
        size = (max(1, self.view.panel.winfo_width()), max(1, self.view.panel.winfo_height()))
        if size == self.render_size:
            return
        photo = ImageOps.contain(self.original, size, Image.Resampling.LANCZOS)
        self.large = ImageTk.PhotoImage(photo, master=self.root)
        self.viewer.configure(image=self.large, text='')
        self.render_size = size

    def close(self):
        if self.render_pending is not None:
            self.root.after_cancel(self.render_pending)
            self.render_pending = None
        if self.large_task:
            self.large_task.cancel()
            self.large_task = None
        if self.viewer is not None:
            self.viewer.destroy()
            self.viewer = None
            self.root.unbind('<Escape>')
            self.view.view_photo.configure(text='View photo')
            if self.view.has_more:
                self.view.older.configure(state='normal')
        self.original = self.large = self.render_size = None

    def clear(self):
        self.close()
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        for task in self.tasks:
            task.cancel()
        self.requested.clear()
        self.icons.clear()

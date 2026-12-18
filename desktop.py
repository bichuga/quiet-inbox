"""Windows desktop entry point for Quiet Inbox."""
import asyncio
import ctypes
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox, simpledialog
import webbrowser

import pywintypes
import qrcode
import win32cred
from telethon import TelegramClient, errors, events
from telethon.sessions import MemorySession

from quiet_inbox import API_TARGET, inspect_chat, remember_api, saved_api, valid_api
from review import Review, content

HERE = Path(__file__).resolve().parent
INK, MUTED, PAPER, ACCENT = '#171833', '#535773', '#f4f5fb', '#5142bc'


class Window:
    def __init__(self, root, load_api=saved_api):
        self.root = root
        self.load_api = load_api
        root.title('Quiet Inbox')
        root.iconbitmap(str(HERE / 'quiet.ico'))
        root.configure(bg=PAPER)
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.scale = min(1.8, root.winfo_fpixels('1i') / 96,
                         (root.winfo_screenheight() - 135) / 790,
                         (root.winfo_screenwidth() - 48) / 908)
        self.logo = tk.PhotoImage(file=str(HERE / 'mark.png')).subsample(2)
        self.task = None
        self.review = None
        self.closing = self.live = self.stopping = self.finished = False
        self.setup()

    def px(self, n):
        return max(1, round(n * self.scale))

    def font(self, size, bold=False):
        return ('Segoe UI', -self.px(size), 'bold' if bold else 'normal')

    def page(self, step, title):
        for widget in self.root.winfo_children():
            widget.destroy()
        self.root.unbind('<Return>')
        top = tk.Frame(self.root, bg=PAPER)
        top.pack(fill='x', padx=self.px(32), pady=self.px(18))
        tk.Label(top, image=self.logo, bg=PAPER).pack(side='left')
        tk.Label(top, text='Quiet Inbox', bg=PAPER, fg=INK,
                 font=self.font(22, True)).pack(side='left', padx=self.px(9))
        tk.Label(top, text=step, fg='#087657' if step == 'LIVE' else ACCENT,
                 font=self.font(12, True), bg=PAPER).pack(side='right')
        shell = tk.Frame(self.root, bg='white', highlightbackground='#e3e4ef', highlightthickness=1)
        shell.pack(fill='both', expand=True, padx=self.px(26))
        self.box = tk.Frame(shell, bg='white')
        self.box.pack(fill='both', expand=True, padx=self.px(26), pady=self.px(21))
        tk.Frame(self.box, width=self.px(438), height=1, bg='white').pack()
        self.label(title, 24, INK, True, 0)
        tk.Label(self.root, text='Independent Telegram client   /   Windows   /   v1.0.0',
                 font=self.font(12), fg=MUTED, bg=PAPER).pack(pady=self.px(14))

    def label(self, text, size=15, color=MUTED, bold=False, gap=8):
        item = tk.Label(self.box, text=text, font=self.font(size, bold), fg=color,
                        bg='white', justify='left', anchor='w', wraplength=self.px(432))
        item.pack(fill='x', pady=(self.px(gap), 0))
        return item

    def button(self, title, action, primary=True):
        bg, fg = (ACCENT, 'white') if primary else ('#eceafb', ACCENT)
        item = tk.Button(self.box, text=title, command=action, font=self.font(15, True),
                         fg=fg, bg=bg, activebackground='#4134a5', activeforeground='white',
                         bd=0, cursor='hand2', pady=self.px(9), relief='flat')
        item.pack(fill='x', pady=(self.px(12), 0))

    def field(self, title):
        self.label(title, 14, INK, True, 11)
        wrap = tk.Frame(self.box, bg='#c6c9de')
        wrap.pack(fill='x', pady=(self.px(4), 0))
        entry = tk.Entry(wrap, font=self.font(16), fg=INK, bg='#fafaff',
                         show='*' if title.endswith('hash') else '', relief='flat')
        entry.pack(fill='x', padx=1, pady=1, ipady=self.px(6))
        return entry

    def setup(self):
        self.live = self.stopping = False
        aid, ahash, can_save = self.load_api()
        self.page('01   /   CONNECT', 'Connect your Telegram account')
        if aid:
            self.label('Your API details are saved on this PC. Use Telegram on your phone to sign in.')
            self.label('You will start in Preview. Chats stay in your inbox until you turn on Live mode.')
            self.button('Continue to QR sign-in', lambda: self.start(aid, ahash, False))
            self.button('Forget saved API details', self.forget, False)
        else:
            self.label('Get two details from Telegram once. Use your own account and keep both values private.')
            self.button('Open my.telegram.org', lambda: webbrowser.open('https://my.telegram.org/'), False)
            self.label('1. Sign in and choose API development tools.\n2. If prompted, create an app with a title, a unique short name and Desktop as the platform.\n3. Copy the two values into these fields.', 14)
            number = self.field('App api_id')
            key = self.field('App api_hash')
            self.label('Windows Credential Manager will save these after sign-in.' if can_save else
                       'Saved details unavailable. Enter them for this session only.', 13)

            def submit():
                a, b = number.get().strip(), key.get().strip()
                if not valid_api(a, b):
                    messagebox.showwarning('Check the two values', 'The ID is a number. The hash has 32 characters, using 0-9 and a-f.')
                    return
                self.start(int(a), b, can_save)

            self.button('Continue to QR sign-in', submit)
            self.root.bind('<Return>', lambda e: submit())
            number.focus_set()
        self.label('This app uses the Telegram API with full account access. Your login session stays in memory.', 13)

    def forget(self):
        if messagebox.askyesno('Forget API details?', 'You will need your API ID and hash again next time.'):
            try:
                win32cred.CredDelete(API_TARGET, win32cred.CRED_TYPE_GENERIC)
            except pywintypes.error:
                messagebox.showerror('Quiet Inbox', 'Check Windows Credential Manager to remove this entry.')
            self.setup()

    def start(self, aid, ahash, save):
        if self.task and not self.task.done():
            return
        self.page('02   /   SIGN IN', 'Connecting to Telegram...')
        self.button('Cancel', self.stop, False)
        self.task = asyncio.create_task(self.session(aid, ahash, save))

    def scan(self, url):
        self.page('02   /   SIGN IN', 'Scan with Telegram')
        self.label('On your phone, open Telegram and go to Settings > Devices > Link Desktop Device. Scan this code and approve the login.')
        qr = qrcode.QRCode(border=4)
        qr.add_data(url)
        matrix = qr.get_matrix()
        unit = max(3, self.px(244) // len(matrix))
        size = unit * len(matrix)
        canvas = tk.Canvas(self.box, width=size, height=size, bg='white', highlightthickness=0)
        canvas.pack(pady=self.px(7))
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    canvas.create_rectangle(x*unit, y*unit, (x+1)*unit, (y+1)*unit, fill=INK, outline='')
        self.label('This private code refreshes automatically. Never share it.', 13, INK, True)
        self.button('Back', self.stop, False)

    def toggle(self):
        if not self.live and not messagebox.askyesno('Turn on Live mode?',
                'Mute and archive matching new private chats across your Telegram account? Legitimate new senders can also be filtered. No messages will be deleted.'):
            return
        self.live = not self.live
        self.review.mode_changed()

    async def authenticate(self, client):
        await asyncio.wait_for(client.connect(), 25)
        qr = await client.qr_login()
        for _ in range(12):
            self.scan(qr.url)
            try:
                await qr.wait()
                return
            except asyncio.TimeoutError:
                await qr.recreate()
            except errors.SessionPasswordNeededError:
                self.page('02   /   SIGN IN', 'Two-step verification')
                for attempt in range(3):
                    prompt = 'Incorrect password. Try again.' if attempt else 'Enter your Telegram two-step verification password.'
                    value = simpledialog.askstring('Quiet Inbox', prompt, show='*', parent=self.root)
                    if not value:
                        raise asyncio.CancelledError
                    try:
                        await client.sign_in(password=value)
                        return
                    except errors.PasswordHashInvalidError:
                        if attempt == 2:
                            raise
                    finally:
                        value = None
        raise asyncio.TimeoutError

    async def session(self, aid, ahash, save):
        client = TelegramClient(MemorySession(), aid, ahash, device_model='Quiet Inbox',
                                sequential_updates=True, connection_retries=2)
        connected = False
        problem = ''

        async def receive(event):
            if self.stopping:
                return
            try:
                result = await inspect_chat(client, event, self.live, lambda: self.live and not self.stopping)
                if result and not self.stopping:
                    sender = await event.get_sender()
                    if sender and not self.stopping:
                        self.review.add(sender, event.date, result, content(event.message))
            except Exception:
                if not self.stopping:
                    self.review.note.configure(text='Could not finish checking a chat. Review your inbox in Telegram.')

        try:
            await self.authenticate(client)
            connected = True
            if save and not remember_api(aid, ahash):
                messagebox.showwarning('Quiet Inbox', 'Windows could not save the API details. You can continue for now.')
            self.review = Review(self, client)
            client.add_event_handler(receive, events.NewMessage(incoming=True))
            await client.disconnected
            problem = 'Telegram disconnected. Check your internet connection and try again.'
        except asyncio.CancelledError:
            pass
        except errors.FloodWaitError as exc:
            problem = f'Telegram requested a pause. Wait {exc.seconds} seconds before trying again.'
        except errors.ApiIdInvalidError:
            problem = 'Telegram rejected the API details. Check both values and try again.'
        except errors.PasswordHashInvalidError:
            problem = 'Password rejected. Check your Telegram two-step password.'
        except asyncio.TimeoutError:
            problem = 'Connection or QR code timed out. Please try again.'
        except Exception as exc:
            problem = f'Could not connect ({type(exc).__name__}). Check your connection and API details.'
        finally:
            self.stopping = True
            self.live = False
            client.remove_event_handler(receive)
            if self.review:
                if self.review.action:
                    self.review.action.cancel()
                self.review.cancel_reads()
                self.review = None
            self.page('DISCONNECTING', 'Closing your session...')
            try:
                if connected:
                    if not client.is_connected():
                        await asyncio.wait_for(client.connect(), 8)
                    if not await asyncio.wait_for(client.log_out(), 8):
                        raise RuntimeError
            except Exception:
                messagebox.showwarning('Check Telegram devices', 'Sign-out unconfirmed. Open Telegram > Settings > Devices and end the Quiet Inbox session.')
            finally:
                if client.is_connected():
                    await client.disconnect()
                if self.closing:
                    self.finished = True
                else:
                    self.setup()
                    if problem:
                        messagebox.showerror('Quiet Inbox', problem)

    def stop(self):
        if self.review and self.review.action:
            self.closing = False
            self.review.note.configure(text='Please wait for Telegram to finish the current action before signing out.')
            return
        if not self.stopping and self.task and not self.task.done():
            self.stopping = True
            self.live = False
            self.task.cancel()

    def close(self):
        self.closing = True
        if self.task and not self.task.done():
            self.stop()
        else:
            self.finished = True


async def main():
    ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    if '--self-test' in sys.argv:
        # Exercise the packaged dependencies without accessing user data or the network.
        root.withdraw()
        app = Window(root, lambda: (None, None, True))
        root.update_idletasks()
        assert app.box.winfo_reqwidth() > 0
        app.scan('https://example.org')
        app.review = Review(app, None)
        app.live = True
        app.review.mode_changed()
        root.update_idletasks()
        root.destroy()
        return
    app = Window(root)
    while not app.finished:
        root.update()
        await asyncio.sleep(0.02)
    root.destroy()


if __name__ == '__main__':
    asyncio.run(main())

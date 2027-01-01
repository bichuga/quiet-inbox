"""Windows desktop entry point for Quiet Inbox."""
import asyncio
import ctypes
from pathlib import Path
import shutil
import sys
from threading import Event
import tkinter as tk
import dialogs as messagebox
import webbrowser

import pywintypes
import qrcode
import win32cred
from telethon import TelegramClient, errors, events
from telethon.sessions import StringSession

from quiet_inbox import API_TARGET, remember_api, saved_api, valid_api
from review import Review
from saved_chats import SavedChats
from session_vault import forget_session, load_mode, load_session, remember_mode, remember_session
import updates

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
                         (root.winfo_screenwidth() - 48) / 991)
        self.logo = tk.PhotoImage(file=str(HERE / 'mark.png')).subsample(2)
        self.task = None
        self.saved_login = None
        self.signing_out = False
        self.review = None
        self.saved_chats = SavedChats()
        self.available_update = self.update_task = self.pending_install = None
        self.offered_update = None
        self.update_activity = self.cancel_download = None
        self.closing = self.live = self.stopping = self.finished = False
        self.setup()

    def px(self, n):
        return max(1, round(n * self.scale))

    def font(self, size, bold=False):
        return ('Segoe UI', -self.px(size), 'bold' if bold else 'normal')

    def page(self, step, title):
        if step != 'REVIEW' and self.root.resizable()[0]:
            if self.root.state() == 'zoomed':
                self.root.state('normal')
            self.root.minsize(1, 1)
            self.root.geometry('')
            self.root.resizable(False, False)
        for widget in self.root.winfo_children():
            widget.destroy()
        self.root.unbind('<Return>')
        top = tk.Frame(self.root, bg=PAPER)
        top.pack(fill='x', padx=self.px(32), pady=self.px(18))
        tk.Label(top, image=self.logo, bg=PAPER).pack(side='left')
        tk.Label(top, text='Quiet Inbox', bg=PAPER, fg=INK,
                 font=self.font(22, True)).pack(side='left', padx=self.px(9))
        if step != 'REVIEW':
            tk.Label(top, text=step, fg=ACCENT,
                     font=self.font(12, True), bg=PAPER).pack(side='right')
        shell = tk.Frame(self.root, bg='white', highlightbackground='#e3e4ef', highlightthickness=1)
        shell.pack(fill='both', expand=True, padx=self.px(26))
        self.box = tk.Frame(shell, bg='white')
        self.box.pack(fill='both', expand=True, padx=self.px(26), pady=self.px(21))
        tk.Frame(self.box, width=self.px(438), height=1, bg='white').pack()
        self.label(title, 24, INK, True, 0)
        footer = tk.Frame(self.root, bg=PAPER)
        footer.pack(fill='x', padx=self.px(27), pady=self.px(9))
        tk.Label(footer, text=f'Independent Telegram client   /   Windows   /   v{updates.VERSION}',
                 font=self.font(12), fg=MUTED, bg=PAPER).pack(side='left')
        self.update_button = tk.Button(footer, command=self.update_clicked, font=self.font(12, True),
                                       fg=ACCENT, bg=PAPER, bd=0, cursor='hand2')
        self.update_button.pack(side='right')
        self.update_button_state(self.update_activity)

    def update_button_state(self, busy=None):
        self.update_activity = busy
        self.update_button.configure(
            text=busy or (f'Update available ({self.available_update.tag})' if self.available_update else
                          'Check for updates'), state='disabled' if busy else 'normal')

    def scheduled_update_check(self):
        if not self.closing and (self.update_task is None or self.update_task.done()):
            self.update_task = asyncio.create_task(self.check_update(manual=False))
        self.root.after(24 * 60 * 60 * 1000, self.scheduled_update_check)

    def update_clicked(self):
        if self.closing or (self.update_task and not self.update_task.done()):
            return
        if self.available_update:
            self.offered_update = self.available_update.tag
            self.update_task = asyncio.create_task(self.install_update(self.available_update))
        else:
            self.update_task = asyncio.create_task(self.check_update(manual=True))

    async def check_update(self, manual):
        if manual:
            self.update_button_state('Checking for updates…')
        try:
            self.available_update = await asyncio.to_thread(updates.check_release)
        except (OSError, ValueError, TypeError, AttributeError):
            if manual and not self.closing:
                messagebox.showerror('Quiet Inbox update', 'Could not check GitHub. Try again in a moment.',
                                     parent=self.root)
        else:
            if not self.closing:
                if self.available_update and manual:
                    self.offered_update = self.available_update.tag
                    await self.install_update(self.available_update)
                elif self.available_update:
                    self.root.after_idle(self.offer_update)
                elif manual:
                    messagebox.showinfo('Quiet Inbox update', f'Version {updates.VERSION} is up to date.',
                                        parent=self.root)
        finally:
            self.update_button_state()

    def offer_update(self):
        update = self.available_update
        if self.closing or not update or update.tag == self.offered_update:
            return
        if (self.root.grab_current() or self.root.state() == 'iconic'
                or (self.update_task and not self.update_task.done())
                or (self.task and not self.task.done() and (self.review is None or self.stopping))
                or (self.review and self.review.action)):
            self.root.after(5000, self.offer_update)
            return
        self.offered_update = update.tag
        self.update_task = asyncio.create_task(self.install_update(update))

    async def install_update(self, update):
        if not updates.is_installed() or not update.digest:
            if messagebox.askyesno('Quiet Inbox update', f'{update.tag} is available. Open the GitHub release?',
                                   parent=self.root, accept='View release', cancel='Later'):
                webbrowser.open(f'{updates.RELEASES}/tag/{update.tag}')
            return
        if not messagebox.askyesno('Update Quiet Inbox?',
                f'Quiet Inbox {update.tag} is available. Install it and reopen the app?',
                parent=self.root, accept='Update now', cancel='Later'):
            return
        self.update_button_state('Downloading update…')
        self.cancel_download = Event()
        package = None
        try:
            package = await asyncio.to_thread(updates.download_update, update, self.cancel_download)
            if self.closing:
                return
            if self.review and self.review.action:
                messagebox.showinfo('Finish current action', 'Wait for Telegram to finish, then try the update again.',
                                    parent=self.root)
                return
            self.pending_install = (package, update)
            package = None
            self.close()
        except (OSError, ValueError):
            if not self.closing:
                messagebox.showerror('Quiet Inbox update', 'Could not download and verify the installer. Try again.',
                                     parent=self.root)
        finally:
            self.cancel_download = None
            if package:
                shutil.rmtree(package.parent, ignore_errors=True)
            self.update_button_state()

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

    def setup(self, problem=''):
        self.live = self.stopping = False
        self.auto_spam = None
        self.account_id = None
        aid, ahash, can_save = self.load_api()
        saved = load_session(aid) if aid else None
        self.saved_login = (aid, ahash, saved) if saved is not None else None
        self.page('01   /   CONNECT', 'Connect your Telegram account')
        if problem:
            self.label(problem, color='#b42b49', bold=True)
        if self.saved_chats.path.is_file():
            self.button('Blocked', self.open_blocked, False)
        if self.saved_login:
            self.label('Your Telegram sign-in is saved for this Windows user.')
            self.button('Reconnect to Telegram', self.resume_saved)
            self.button('Forget saved sign-in', self.forget_login, False)
            self.button('Forget saved API details', self.forget, False)
            return

        remember = tk.BooleanVar(self.root, value=True)

        def remember_box():
            tk.Checkbutton(self.box, text='Keep me signed in on this PC', variable=remember,
                           font=self.font(14), bg='white', fg=INK, activebackground='white',
                           anchor='w').pack(fill='x', pady=(self.px(8), 0))

        if aid:
            self.label('Your API details are saved on this PC. Use Telegram on your phone to sign in.')
            remember_box()
            self.button('Continue to QR sign-in', lambda: self.start(aid, ahash, False, remember.get()))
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
                    messagebox.showwarning('Check the two values', 'The ID is a number. The hash has 32 characters, using 0-9 and a-f.', parent=self.root)
                    return
                self.start(int(a), b, can_save, can_save and remember.get())

            if can_save:
                remember_box()
            self.button('Continue to QR sign-in', submit)
            self.root.bind('<Return>', lambda e: submit())
            number.focus_set()
        self.label('This app uses the Telegram API with full account access. Remembered sign-ins stay in Windows Credential Manager.', 13)

    def open_blocked(self):
        self.review = Review(self, None, offline=True)

    def close_blocked(self):
        if self.review.action:
            self.review.note.configure(text='Please wait for the current action to finish.')
            return
        self.review.cancel_reads()
        self.review = None
        self.setup()

    def resume_saved(self):
        if self.saved_login:
            aid, ahash, saved = self.saved_login
            self.start(aid, ahash, False, True, saved)

    def remove_saved_login(self):
        if forget_session():
            self.saved_login = None
            return True
        messagebox.showwarning('Quiet Inbox', 'Windows could not remove the saved sign-in. Remove Quiet Inbox - Telegram session in Windows Credential Manager.', parent=self.root)
        return False

    def forget_login(self):
        if messagebox.askyesno('Forget saved sign-in?', 'Remove the saved session from this PC? To end it on Telegram too, go to Settings > Devices in Telegram.', parent=self.root):
            self.remove_saved_login()
            self.setup()

    def forget(self):
        if messagebox.askyesno('Forget API details?', 'Remove the API details and any saved sign-in from this PC? You will need the API details and a new QR scan next time.', parent=self.root):
            if not self.remove_saved_login():
                return
            try:
                win32cred.CredDelete(API_TARGET, win32cred.CRED_TYPE_GENERIC)
            except pywintypes.error:
                messagebox.showerror('Quiet Inbox', 'Check Windows Credential Manager to remove this entry.', parent=self.root)
            self.setup()

    def start(self, aid, ahash, save_api, remember, saved=None):
        if self.closing or (self.task and not self.task.done()):
            return
        self.signing_out = False
        self.page('02   /   SIGN IN', 'Connecting to Telegram...')
        self.button('Cancel', self.stop, False)
        self.task = asyncio.create_task(self.session(aid, ahash, save_api, remember, saved))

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

    def set_mode(self, mode):
        if mode == self.mode or self.stopping:
            return
        if mode == 'block':
            if not messagebox.askyesno('Turn on auto block & report?',
                    'Automatically filter and block people who start a new private chat '
                    'and are outside your Telegram contacts? Quiet Inbox will also report them when Telegram '
                    'allows it. This applies even to legitimate first-time senders.',
                    parent=self.root, accept='Enable Auto-Block'):
                return
        elif mode == 'filter' and not self.live:
            if not messagebox.askyesno('Turn on Auto-Filter?',
                    'Mute and archive matching new private chats across your Telegram account?',
                    parent=self.root, accept='Enable Auto-Filter'):
                return
        try:
            remember_mode(self.account_id, mode)
        except pywintypes.error:
            messagebox.showerror('Mode could not be saved',
                                 'Windows could not save your choice. The mode has stayed as it was.',
                                 parent=self.root)
            return
        self.apply_mode(mode)
        self.review.mode_changed()
        if self.task and not self.task.done():
            self.review.start_lookback()

    @property
    def mode(self):
        return 'block' if self.auto_spam is not None else 'filter' if self.live else 'preview'

    def apply_mode(self, mode):
        self.live = mode != 'preview'
        self.auto_spam = object() if mode == 'block' else None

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
                    value = messagebox.askstring('Two-step verification', prompt, show='*', parent=self.root)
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

    async def session(self, aid, ahash, save_api, remember, saved):
        client = TelegramClient(saved if saved is not None else StringSession(), aid, ahash,
                                device_model='Quiet Inbox',
                                sequential_updates=True, connection_retries=2)
        authorized = False
        remembered = saved is not None
        problem = ''

        async def receive(event):
            if self.stopping:
                return
            try:
                await self.review.receive(event)
            except Exception:
                if not self.stopping:
                    self.review.note.configure(text='Could not finish checking a chat. Review your inbox in Telegram.')

        try:
            if remembered:
                try:
                    await asyncio.wait_for(client.connect(), 25)
                    account = await asyncio.wait_for(client.get_me(), 15)
                    authorized = bool(account)
                except (errors.UnauthorizedError, errors.AuthKeyDuplicatedError):
                    authorized = False
                if not authorized:
                    self.remove_saved_login()
                    problem = 'The saved Telegram sign-in is no longer valid. Sign in again with a QR code.'
                    return
            else:
                await self.authenticate(client)
                authorized = True
                account = await asyncio.wait_for(client.get_me(), 15)
                if save_api and not remember_api(aid, ahash):
                    remember = False
                    messagebox.showwarning('Quiet Inbox', 'Windows could not save the API details or remember your sign-in. You can continue for now.', parent=self.root)
                if remember:
                    remembered = remember_session(aid, client.session)
                    if not remembered:
                        messagebox.showwarning('Quiet Inbox', 'Windows could not save your Telegram sign-in. You can continue for now.', parent=self.root)
            self.account_id = account.id if account else None
            self.apply_mode(load_mode(self.account_id))
            self.review = Review(self, client)
            client.add_event_handler(receive, events.NewMessage(incoming=True))
            self.review.start_lookback()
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
            self.auto_spam = None
            client.remove_event_handler(receive)
            if self.review:
                if self.review.action:
                    self.review.action.cancel()
                self.review.cancel_reads()
                self.review = None
            sign_out = self.signing_out or (authorized and not remembered)
            self.page('DISCONNECTING', 'Signing out…' if sign_out else 'Disconnecting from Telegram…')
            if self.signing_out and remembered:
                self.remove_saved_login()
            try:
                if authorized and sign_out:
                    if not client.is_connected():
                        await asyncio.wait_for(client.connect(), 8)
                    if not await asyncio.wait_for(client.log_out(), 8):
                        raise RuntimeError
            except Exception:
                messagebox.showwarning('Check Telegram devices', 'Sign-out unconfirmed. Open Telegram > Settings > Devices and end the Quiet Inbox session.', parent=self.root)
            finally:
                try:
                    if client.is_connected():
                        await client.disconnect()
                finally:
                    if self.closing:
                        self.finished = True
                    else:
                        self.setup(problem)

    def sign_out(self):
        self.stop(sign_out=True)

    def stop(self, sign_out=False):
        if self.review and self.review.action and not self.review.auto_running:
            self.closing = False
            self.review.note.configure(text='Please wait for Telegram to finish the current action before signing out.')
            return
        if not self.stopping and self.task and not self.task.done():
            self.signing_out = sign_out
            self.stopping = True
            self.live = False
            self.auto_spam = None
            self.task.cancel()

    def close(self):
        if self.review and self.review.offline:
            if self.review.action:
                self.review.note.configure(text='Please wait for the current action to finish.')
                return
            self.review.cancel_reads()
            self.review = None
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
        from telethon import types
        app.review.add(types.User(100, first_name='Offline'), None, 'preview', '')
        app.live = True
        app.review.mode_changed()
        root.update_idletasks()
        root.destroy()
        return
    app = Window(root)
    if '--update-failed' in sys.argv:
        messagebox.showerror('Update could not finish', 'Quiet Inbox reopened without finishing the update. Try again from the footer.', parent=root)
    app.resume_saved()
    root.after(2000, app.scheduled_update_check)
    while not app.finished:
        root.update()
        await asyncio.sleep(0.02)
    if app.cancel_download:
        root.withdraw()
        app.cancel_download.set()
        await app.update_task
    if app.pending_install:
        try:
            updates.launch_install(*app.pending_install)
        except OSError:
            shutil.rmtree(app.pending_install[0].parent, ignore_errors=True)
            messagebox.showerror('Quiet Inbox update', 'Could not start Windows Installer. Open Quiet Inbox to retry.',
                                 parent=root)
    root.destroy()


if __name__ == '__main__':
    asyncio.run(main())

"""Windows desktop entry point for Quiet Inbox."""
import asyncio
from pathlib import Path
import shutil
import sys
from threading import Event
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLineEdit,
                               QMainWindow, QMenu, QScrollArea, QVBoxLayout, QWidget)

import theme
import dialogs as messagebox
import webbrowser

import pywintypes
import qrcode
from photos import pixmap
import win32cred
from telethon import TelegramClient, errors, events
from telethon.sessions import StringSession

from quiet_inbox import API_TARGET, remember_api, saved_api, valid_api
from review import Review
from saved_chats import SavedChats
from session_vault import forget_session, load_mode, load_session, remember_mode, remember_session
import updates

HERE = Path(__file__).resolve().parent
class MainWindow(QMainWindow):
    def closeEvent(self, event):
        event.ignore()
        self.controller.close()


def make_window():
    app = QApplication.instance() or QApplication([])
    app.setStyle('Fusion')
    app.setFont(QFont('Segoe UI', 10))
    theme.apply(app)
    app.styleHints().colorSchemeChanged.connect(lambda: theme.apply(app))
    return app, MainWindow()


class Window:
    def __init__(self, root, load_api=saved_api):
        self.root = root
        self.qt = QApplication.instance()
        self.load_api = load_api
        root.controller = self
        root.setWindowTitle('Quiet Inbox')
        root.setWindowIcon(QIcon(str(HERE / 'quiet.ico')))
        root.resize(560, 680)
        self.logo = QPixmap(str(HERE / 'mark.png')).scaled(
            34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

        self.task = None
        self.saved_login = None
        self.signing_out = False
        self.review = None
        self.saved_chats = SavedChats()
        self.available_update = self.update_task = self.pending_install = None
        self.offered_update = self.announced_update = None
        self.update_activity = self.cancel_download = None
        self.closing = self.live = self.stopping = self.finished = False
        self.setup()

    def page(self, step, title):
        previous = self.root.takeCentralWidget()
        if previous:
            previous.hide()
            previous.deleteLater()
        page = QWidget()
        self.root.setCentralWidget(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 12, 16, 10)
        outer.setSpacing(12)
        self.header = QHBoxLayout()
        outer.addLayout(self.header)
        logo = theme.label()
        logo.setPixmap(self.logo)
        self.header.addWidget(logo)
        self.header.addWidget(theme.label('Quiet Inbox', 16, bold=True))
        self.header.addStretch()
        self.settings = theme.button('⚙', self.show_settings, 'icon', 'Settings')
        self.header.addWidget(self.settings)
        self.settings_menu = QMenu(self.settings)
        self.update_button = self.settings_menu.addAction('Check for updates', self.update_clicked)
        if step == 'REVIEW':
            self.settings_menu.addAction('Sign out', self.sign_out)
        self.settings_menu.addSeparator()
        self.settings_menu.addAction(f'About Quiet Inbox {updates.VERSION}', self.about)
        self.update_banner = QWidget()
        self.update_banner.setObjectName('updateBanner')
        banner = QHBoxLayout(self.update_banner)
        banner.setContentsMargins(12, 6, 6, 6)
        self.update_notice = theme.label(bold=True, wrap=True)
        banner.addWidget(self.update_notice, 1)
        self.update_cta = theme.button('Update…', self.update_clicked, 'primary')
        banner.addWidget(self.update_cta)
        outer.addWidget(self.update_banner)
        self.update_button_state(self.update_activity)
        self.box = QWidget()
        self.form = QVBoxLayout(self.box)
        if step in ('REVIEW', 'OFFLINE'):
            old_minimum = self.root.minimumWidth()
            self.root.setMinimumSize(690, 460)
            if old_minimum <= 460 and not self.root.isMaximized():
                self.root.resize(1030, 690)
            self.form.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(self.box, 1)
        else:
            self.root.setMinimumSize(460, 385)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            self.box.setObjectName('surface')
            self.form.setContentsMargins(24, 20, 24, 20)
            self.form.setAlignment(Qt.AlignmentFlag.AlignTop)
            scroll.setWidget(self.box)
            outer.addWidget(scroll, 1)
            self.form.addWidget(theme.label(title, 19, bold=True, wrap=True))

    def about(self):
        notices = Path(sys.executable).parent / 'NOTICES.txt' if getattr(sys, 'frozen', False) else HERE / 'NOTICES.txt'
        if messagebox.askyesno(f'Quiet Inbox {updates.VERSION}',
                'Independent Telegram client for Windows. Uses Qt and PySide6 under the GNU LGPL v3.',
                parent=self.root, accept='View notices', cancel='Close'):
            webbrowser.open(notices.as_uri())

    def show_settings(self):
        self.settings_menu.popup(self.settings.mapToGlobal(self.settings.rect().bottomLeft()))

    def update_button_state(self, busy=None):
        self.update_activity = busy
        update = self.available_update
        self.update_button.setText(busy or (f'Update available ({update.tag})' if update
                                           else 'Check for updates'))
        self.update_button.setEnabled(not busy)
        self.update_banner.setVisible(update is not None)
        if update:
            self.update_notice.setText(busy or f'Quiet Inbox {update.tag.lstrip("v")} is available')
            can_install = updates.is_installed() and update.digest
            self.update_cta.setText('Update…' if can_install else 'View release…')
            self.update_cta.setEnabled(not busy)

    def scheduled_update_check(self):
        if not self.closing and (self.update_task is None or self.update_task.done()):
            self.update_task = asyncio.create_task(self.check_update(manual=False))
        QTimer.singleShot(24 * 60 * 60 * 1000, self.root, self.scheduled_update_check)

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
                    tag = self.available_update.tag
                    if tag != self.announced_update:
                        self.announced_update = tag
                        if self.root.isMinimized():
                            QApplication.alert(self.root, 0)
                    QTimer.singleShot(0, self.root, self.offer_update)
                elif manual:
                    messagebox.showinfo('Quiet Inbox update', f'Version {updates.VERSION} is up to date.',
                                        parent=self.root)
        finally:
            self.update_button_state()

    def offer_update(self):
        update = self.available_update
        if self.closing or not update or update.tag == self.offered_update:
            return
        if (QApplication.activeModalWidget() or QApplication.activePopupWidget() or self.root.isMinimized()
                or (self.update_task and not self.update_task.done())
                or (self.task and not self.task.done() and (self.review is None or self.stopping))
                or (self.review and self.review.action)):
            QTimer.singleShot(5000, self.root, self.offer_update)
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

    def label(self, text, size=10, role='muted', bold=False):
        item = theme.label(text, size, bold=bold, role=role, wrap=True)
        self.form.addWidget(item)
        return item

    def button(self, title, action, primary=True):
        self.form.addWidget(theme.button(title, action, 'primary' if primary else None))

    def field(self, title):
        caption = self.label(title, bold=True)
        entry = QLineEdit()
        entry.setAccessibleName(title)
        caption.setBuddy(entry)
        if title.endswith('hash'):
            entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.form.addWidget(entry)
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
            self.label(problem, role='problem', bold=True)
        if self.saved_chats.path.is_file():
            self.button('Matched', self.open_blocked, False)
        if self.saved_login:
            self.label('Your Telegram sign-in is saved for this Windows user.')
            self.button('Reconnect to Telegram', self.resume_saved)
            self.button('Forget saved sign-in', self.forget_login, False)
            self.button('Forget saved API details', self.forget, False)
            return

        remember = QCheckBox('Keep me signed in on this PC')
        remember.setChecked(True)

        def remember_box():
            self.form.addWidget(remember)

        if aid:
            self.label('Your API details are saved on this PC. Use Telegram on your phone to sign in.')
            remember_box()
            self.button('Continue to QR sign-in', lambda: self.start(aid, ahash, False, remember.isChecked()))
            self.button('Forget saved API details', self.forget, False)
        else:
            self.label('Get two details from Telegram once. Use your own account and keep both values private.')
            self.button('Open my.telegram.org', lambda: webbrowser.open('https://my.telegram.org/'), False)
            self.label('1. Sign in and choose API development tools.\n2. If prompted, create an app with a title, a unique short name and Desktop as the platform.\n3. Copy the two values into these fields.', 10)
            number = self.field('App api_id')
            key = self.field('App api_hash')
            self.label('Windows Credential Manager will save these after sign-in.' if can_save else
                       'Saved details unavailable. Enter them for this session only.', 9)

            def submit():
                a, b = number.text().strip(), key.text().strip()
                if not valid_api(a, b):
                    messagebox.showwarning('Check the two values', 'The ID is a number. The hash has 32 characters, using 0-9 and a-f.', parent=self.root)
                    return
                self.start(int(a), b, can_save, can_save and remember.isChecked())

            if can_save:
                remember_box()
            self.button('Continue to QR sign-in', submit)
            number.returnPressed.connect(submit)
            key.returnPressed.connect(submit)
            number.setFocus()
        self.label('This app uses the Telegram API with full account access. Remembered sign-ins stay in Windows Credential Manager.', 9)

    def open_blocked(self):
        self.review = Review(self, None, offline=True)

    def close_blocked(self):
        if self.review.action:
            self.review.note.setText('Please wait for the current action to finish.')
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
        image = qr.make_image(fill_color='black', back_color='white').get_image().convert('RGB')
        qr_view = theme.label()
        qr_view.setPixmap(pixmap(image).scaled(
            245, 245, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
        qr_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.form.addWidget(qr_view)
        self.label('This private code refreshes automatically. Never share it.', 10, bold=True)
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
                    self.review.note.setText('Could not finish checking a chat. Review your inbox in Telegram.')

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
            self.review.note.setText('Please wait for Telegram to finish the current action before signing out.')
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
                self.review.note.setText('Please wait for the current action to finish.')
                return
            self.review.cancel_reads()
            self.review = None
        self.closing = True
        if self.task and not self.task.done():
            self.stop()
        else:
            self.finished = True


async def main():
    qt, root = make_window()
    if '--self-test' in sys.argv:
        # Exercise packaged Qt and sign-in widgets without connecting to Telegram.
        app = Window(root, lambda: (None, None, True))
        app.scan('https://example.org')
        app.review = Review(app, None)
        from telethon import types
        app.review.add(types.User(100, first_name='Offline'), None, 'preview', 'A sample')
        root.show()
        qt.processEvents()
        assert app.review.list.count() == 1
        app.review.cancel_reads()
        root.hide()
        return
    app = Window(root)
    root.show()
    if '--update-failed' in sys.argv:
        messagebox.showerror('Update could not finish',
                             'Quiet Inbox reopened without finishing the update. Try again from Settings.',
                             parent=root)
    app.resume_saved()
    QTimer.singleShot(2000, root, app.scheduled_update_check)
    while not app.finished:
        qt.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        await asyncio.sleep(0.015)
    if app.cancel_download:
        root.hide()
        app.cancel_download.set()
        await app.update_task
    if app.pending_install:
        try:
            updates.launch_install(*app.pending_install)
        except OSError:
            shutil.rmtree(app.pending_install[0].parent, ignore_errors=True)
            messagebox.showerror('Quiet Inbox update', 'Could not start Windows Installer. Open Quiet Inbox to retry.',
                                 parent=root)
    root.hide()

if __name__ == '__main__':
    asyncio.run(main())

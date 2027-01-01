<p align="center"><img src="mark.png" width="74" alt=""></p>

<h1 align="center">Quiet Inbox</h1>

<p align="center">Review unfamiliar Telegram senders on Windows. Keep your main inbox quiet and decide who to block.</p>

<p align="center"><strong><a href="https://github.com/bichuga/quiet-inbox/releases/latest/download/QuietInbox-Setup.msi">Download the Windows installer</a></strong> &nbsp; · &nbsp; <a href="https://github.com/bichuga/quiet-inbox/releases/latest/download/QuietInbox.exe">Portable app</a> &nbsp; · &nbsp; <a href="https://github.com/bichuga/quiet-inbox/releases/latest">Release notes</a></p>

Quiet Inbox is an independent Windows app that uses the Telegram API. New accounts start in **Preview**. Choose **Auto-Filter** to automatically mute and archive matching new private chats from strangers. You can also choose **Auto-Block** for new private chats started by people outside your contacts. Deleting a Telegram conversation still requires confirmation.

<p align="center">
  <a href="https://github.com/bichuga/quiet-inbox/releases/download/v1.1.0/QuietInbox-Demo.mp4"><img src="docs/quiet-inbox-demo.jpg" width="900" alt="Quiet Inbox for Windows with the chat review window open. Download the 25-second demo."></a>
  <br>
  <strong><a href="https://github.com/bichuga/quiet-inbox/releases/download/v1.1.0/QuietInbox-Demo.mp4">Download the 25-second demo (MP4)</a></strong> &nbsp; · &nbsp; <a href="#what-the-review-screen-shows">View the screenshot</a>
</p>

The demo shows the 1.1.0 interface with fictional messages. [Video credits](https://github.com/bichuga/quiet-inbox/releases/tag/v1.1.0)

## Get started

You need a 64-bit Windows PC (Windows 10 or 11), a phone signed in to Telegram and your own Telegram API details. The download includes Python and all required libraries. No terminal or Premium subscription is needed.

1. **Install.** Download [QuietInbox-Setup.msi](https://github.com/bichuga/quiet-inbox/releases/latest/download/QuietInbox-Setup.msi), open it, choose **Install**, then **Finish**. To reopen it, search Start for **Quiet Inbox**. The portable version runs directly from the EXE.
2. **Connect once.** In Quiet Inbox, choose **Open my.telegram.org**. Sign in there, choose **API development tools** and create an application if prompted. Enter an app title, a unique short name and Desktop as the platform. Copy **App api_id** and **App api_hash** into Quiet Inbox. [Telegram's instructions](https://core.telegram.org/api/obtaining_api_id) explain how to get them.
3. **Sign in.** Choose **Continue to QR sign-in**. On your phone, open Telegram > Settings > Devices > Link Desktop Device. Scan the code on your own PC, approve the login and enter your two-step password if requested. Leave **Keep me signed in on this PC** selected to reconnect automatically on later launches. Never share a login QR code, API hash or password.
4. **Review.** Select a name to see available messages and local timestamps. Switch between **Preview**, **Auto-Filter**, and **Auto-Block** without signing in again. Quiet Inbox remembers the mode for each signed-in account. Keep the window open or minimized while you want filtering.

The installer and portable app are unsigned. Windows may display an unknown-publisher warning. Download only from this repository and check the [release checksums](https://github.com/bichuga/quiet-inbox/releases/latest/download/SHA256SUMS.txt) before running. If you do not trust the file, stop.

## Updates

Quiet Inbox checks this repository's latest stable release after startup and once a day while open. When a new release is available, Quiet Inbox offers **Update now** or **Later**. Choose **Check for updates** in the footer to check any time. If you installed using the MSI, Quiet Inbox can download and verify the new installer against GitHub's SHA-256 digest. It asks for confirmation before updating, then reopens and reconnects if there is a saved sign-in. The portable app opens the release page so you can download the new EXE.

If you are on v1.0.0, close Quiet Inbox and run the new MSI once to get in-app updates.

## What the review screen shows

<p align="center">
  <a href="docs/chat-review.jpg"><img src="docs/chat-review.jpg" width="800" alt="Quiet Inbox showing fictional senders with profile thumbnails, the earlier two-tab layout, and the Report spam button."></a>
  <br>
  <em>Live mode in 1.4.0 with sample data. Select the screenshot to see it at full size.</em>
</p>

| View | What's in it | Time shown in the list |
| --- | --- | --- |
| Matched | Recent matches and blocked senders. Check the Status column to see which are blocked. | First message or block time |

Choose **Dismiss match** in Matched to remove an entry from the review list without changing Telegram. Choose **Load more** to see additional senders. The message panel shows the latest 20 messages, oldest first. Choose **Older messages** to add earlier messages above them. Times use your PC's local time zone. The conversation panel shows text, captions and attachment labels. Click a sender thumbnail to enlarge the Telegram profile photo in the chat panel. Resize or maximize the window to see it larger. Click the sender name or another part of the row to return to the conversation. You can also click the thumbnail again or click the enlarged photo. If Telegram has no available photo, the sender list displays initials.

**Report spam** asks you to confirm the sender, then requests a spam report and a block. Once the block succeeds, Quiet Inbox removes your copy of the Telegram conversation. [Telegram limits spam reports to eligible chats](https://core.telegram.org/method/messages.reportSpam). The block is still attempted if reporting is unavailable.

Under **Matched**, you can see earlier messages, captions, timestamps and available profile photos. Chat attachments appear as labels. Select **Unblock** to remove the Telegram block. Any previous report remains submitted.

To clear an existing blocked chat from Telegram, select it in **Matched** and choose **Delete from Telegram**. Use **Ctrl-click** to select separate chats or **Shift-click** to select a range. Confirm to remove your Telegram copy while keeping the earlier conversation and available profile photo in Quiet Inbox. Blocks stay in place.


## How filtering works

After connecting or reconnecting, Quiet Inbox checks the previous three days for newly started private conversations, including chats in Telegram’s archive. The selected mode controls the action. Preview lists matches, Auto-Filter mutes and archives them, and Auto-Block attempts to report and block eligible senders. Contacts, already blocked senders, and conversations that started before the lookback window are skipped.

- Preview shows potential matches. It makes no automatic chat changes. Manual Telegram actions affect the real Telegram account.
- Auto-Filter looks for new unread private chats with no visible prior conversation. It skips contacts, bots, verified users, Telegram support, pinned chats, drafts and uncertain cases such as large opening bursts. A legitimate stranger may match. A sender who cleared the history may look new.
- Select **Auto-Block** in Chat review to enable filtering and automatically act on first-time private messages from people outside your Telegram contacts. This includes a simple greeting, even if you already saw it in another app. Quiet Inbox checks the visible history and skips contacts, existing conversations, replied-to chats, pinned chats, drafts, bots and Telegram support.
- Quiet Inbox attempts a spam report if Telegram allows it, then attempts the block. Switch to **Auto-Filter** to mute and archive matches, or choose **Preview** to stop automatic actions. Quiet Inbox restores the mode you last selected for the account.
- Filtering runs after delivery. A first alert can still appear. Automatic actions leave messages available and never reply or mark them read. [Telegram's spam FAQ](https://telegram.org/faq_spam)
- Check Archived Chats regularly. Unarchive **and** unmute a chat in Telegram to restore it. If archiving fails after a mute, the chat can remain muted. Manage blocks in Telegram > Settings > Privacy and Security > Blocked Users. A submitted report cannot be recalled by Quiet Inbox.

## Privacy and removal

Signing in creates a full Telegram user session. Quiet Inbox uses [Telethon](https://github.com/LonamiWebs/Telethon) and connects to Telegram from your PC. No separate filtering server, analytics or AI service receives your messages. The app fetches recent messages to check history and displays conversations on demand. Earlier conversations in **Blocked** remain available after you disconnect or reopen the app. In **Matched**, right-click a sender and choose **Forget conversation** to remove their retained messages and profile photo from Quiet Inbox. Update checks contact GitHub to read release information.

Windows Credential Manager stores your API ID and hash for your Windows user on this PC. When **Keep me signed in on this PC** is selected, the desktop app also saves the Telegram session key under **Quiet Inbox - Telegram session**. Treat the session key like a password because it can grant access to your Telegram account. Software running as your Windows user may be able to read it. Your two-step password is never saved. [Telethon session documentation](https://docs.telethon.dev/en/stable/concepts/sessions.html#string-sessions)

Closing Quiet Inbox stops filtering and keeps a remembered sign-in. **Sign out** removes it and asks Telegram to end the session. If Telegram cannot confirm sign-out, you can end the session in Telegram > Settings > Devices. **Forget saved sign-in** on the connection screen removes the local copy. Use Telegram's Devices screen to end it remotely.

To clear the API details too, choose **Forget saved API details**. You can also remove the **Quiet Inbox - Telegram API** and **Quiet Inbox - Telegram session** entries in Windows Credential Manager > Windows Credentials. The installer and portable EXE share both entries. The command-line client shares the API entry and uses a temporary sign-in.

To remove the app, uninstall it through Windows Settings > Apps > Installed apps, or delete the portable EXE. Use **Sign out** and **Forget saved API details** first if you want to clear your sign-in and API details from this PC. Changes already made in Telegram remain on your account.

## For developers

Use 64-bit Python 3.13 on Windows. For MSI builds, put the WiX 4.0.6 CLI on PATH or set WIX_EXE to its path. The build also accepts --portable-only without WiX.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r build-requirements.txt
.\.venv\Scripts\python.exe test_filter.py .
.\.venv\Scripts\python.exe test_vault.py .
.\.venv\Scripts\python.exe test_session.py
.\.venv\Scripts\python.exe test_review.py
.\.venv\Scripts\python.exe test_updates.py
.\.venv\Scripts\python.exe desktop.py --self-test
.\.venv\Scripts\python.exe build.py
~~~

The offline tests use simulated Telegram data. The credential tests create and remove temporary Windows vault entries with dummy data. Run test_review.py --demo to preview fictional conversations. Run desktop.py to launch from source. The optional quiet_inbox.py command-line client supports --apply. The GUI defaults to Preview for accounts with no saved mode.

Build outputs are in dist. The build runs the packaged GUI self-test and bundles [third-party notices](NOTICES.txt). To report a bug, remove private names, message text, login codes and API details from any screenshots or logs before posting.

# Channels & Connectors

OpenJarvis has two types of integrations:

- **Data connectors** — read-only access to your personal data (Gmail, iMessage, Google Drive, etc.) so your agent can search and research across them
- **Messaging channels** — ways to talk TO your agent from your phone or other platforms (iMessage/SMS, Slack)

---

# Messaging Channels

## iMessage & SMS (via SendBlue)

**What it does:** Gives your agent a phone number. Text it from any phone (iPhone via iMessage, Android via SMS) and the agent responds.

### Setup

1. **Create a SendBlue account:** [sendblue.com](https://www.sendblue.com/) — free tier available
2. **Get your API credentials:** Dashboard → API Keys → copy **API Key ID** and **API Secret Key**
3. **Note your SendBlue phone number** — this is the number people text to reach your agent
4. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → your agent → **Messaging** tab → iMessage/SMS → enter API Key ID, API Secret Key, and phone number
   - The agent will send an "ack" message and a test to verify it works
5. **Set up the webhook** so incoming texts reach your agent:
   - You need a public URL — use [ngrok](https://ngrok.com/) to tunnel to your local server: `ngrok http 9001`
   - Register the webhook URL with SendBlue:
   ```bash
   curl -X PUT https://api.sendblue.co/api/account/webhooks \
     -H "sb-api-key-id: YOUR_KEY" \
     -H "sb-api-secret-key: YOUR_SECRET" \
     -H "Content-Type: application/json" \
     -d '{"webhooks": {"receive": ["https://YOUR-NGROK-URL.ngrok-free.dev/webhooks/sendblue"]}}'
   ```

### How it works

- Someone texts your SendBlue number → SendBlue sends a webhook to your server
- Agent replies "Message received! Working on it now..." instantly
- Agent researches your data (15-60s) → sends the response as iMessage or SMS
- iMessage (blue bubbles) for Apple devices, SMS (green) for Android — automatic

### Troubleshooting

| Issue | Solution |
|-------|----------|
| No response after texting | Check ngrok is running and webhook URL is registered |
| "Disconnected" in Messaging tab | Click Reconnect — server may have restarted |
| ngrok URL changed | Re-register the webhook URL with SendBlue (see step 5) |
| Messages only work one-way | Free tier requires contacts to text the number first |

---

## Slack

**What it does:** DM your agent in Slack and get research responses in the thread.

### Setup

The fastest way is to use the App Manifest — paste this JSON to configure everything at once:

1. Go to [api.slack.com/apps](https://api.slack.com/apps) → **Create New App** → **From an app manifest**
2. Select your workspace, then paste this manifest:

```json
{
    "display_information": { "name": "OpenJarvis" },
    "features": {
        "app_home": {
            "home_tab_enabled": true,
            "messages_tab_enabled": true,
            "messages_tab_read_only_enabled": false
        },
        "bot_user": { "display_name": "OpenJarvis", "always_online": true }
    },
    "oauth_config": {
        "scopes": {
            "bot": [
                "chat:write", "im:write", "im:read", "im:history",
                "users:read", "channels:read", "channels:history",
                "app_mentions:read"
            ]
        }
    },
    "settings": {
        "event_subscriptions": { "bot_events": ["message.im"] },
        "socket_mode_enabled": true
    }
}
```

3. Click **Create** → **Install to Workspace** → **Allow**
4. Copy the **Bot User OAuth Token** (`xoxb-...`) from **OAuth & Permissions**
5. Go to **Basic Information** → **App-Level Tokens** → **Generate Token** → add `connections:write` scope → copy the token (`xapp-...`)
6. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → your agent → **Messaging** tab → Slack → paste both tokens
   - CLI: tokens are stored when you bind the channel

### How it works

- You DM @OpenJarvis in Slack → Socket Mode receives the event in real-time
- Agent replies "Message received! Working on it now..." in a **thread** under your message
- Agent researches (15-60s) → response appears in the same thread
- If processing takes >60s: "Still working! Will reply ASAP" in the thread
- All responses use Slack formatting (*bold*, _italic_, `code`, lists)

### Important Notes

- **Reinstall after changes:** Every time you add scopes or events, reinstall the app
- **App Token vs Bot Token:** Bot Token (`xoxb-`) for API calls, App Token (`xapp-`) for Socket Mode. You need both.
- **Don't use Event Subscriptions UI for Request URL:** With Socket Mode, you don't need one. Use the App Manifest method above.

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Sending messages to this app has been turned off" | App Home → enable Messages Tab → "Allow users to send messages" |
| Bot doesn't respond | Check Socket Mode is enabled + `message.im` event is subscribed + app was reinstalled |
| "missing_scope" error | Add the scope → reinstall the app |
| Bot not visible in Slack | Click "+" next to Direct Messages → search "OpenJarvis" |
| Event Subscriptions won't save | Use the App Manifest method (avoids Request URL requirement) |

---

# Data Connectors

## Gmail

**What it indexes:** Email messages and threads from your Gmail inbox.

### What the assistant can do with your mail (Google sign-in)

When Gmail is connected through Google sign-in, the assistant can **read and search** mail, **move** a message or conversation to another folder, and **write drafts**. A folder is a Gmail label: the assistant adds an existing label you created (or puts the mail back in the inbox) and can take it out of the inbox so it is archived. It never removes your other labels and never creates labels.

A draft, new or a reply to a message you name, is saved in your Gmail **Drafts** folder with the recipients, subject and plain-text body the assistant prepared (`gmail_draft`). Nothing is sent: you open the draft in Gmail, review it and send it yourself. A reply lands in the same conversation, with the original's reply headers, and a reply with no subject keeps "Re: " plus the original subject.

Reading is done by three tools, `gmail_search_emails` (Gmail's search syntax, at most 25 results), `gmail_get_thread` (one conversation with each message's headers and plain-text body) and `gmail_list_unread` (unread mail, by default in the inbox). They only read, and their output is shortened so a small local model can take it in: a message body is cut at 4,000 characters and a conversation at 20,000. Like every tool they are used only when named in `[tools] enabled` in `config.toml`, for example `enabled = ["gmail_search_emails", "gmail_get_thread", "gmail_list_unread"]`. They need Gmail connected through Google sign-in; the app-password connection below does not offer them.

It **cannot** send, delete, move to Trash or Spam, or change read, starred or other system labels. The engine offers no tool for any of these, and `gmail_move` and `gmail_draft` refuse them in code (the draft tool only calls Google's draft-creation endpoint). The Google permission used for moving and drafting (`gmail.modify`) is broader than that on its own, so the limit comes from the tools, not from the permission.

Moving and drafting need that permission. A Gmail connected before it was requested, for reading only, keeps working for reading, and the assistant answers a move with "Reconnect Gmail to allow moving mail" (or "...to allow writing drafts"). Reconnect Gmail once (Desktop: Channels tab, Gmail, Reconnect) to allow it. The app-password connection below is read-only and cannot move mail or write drafts.

### Choosing what Google may share

One Google sign-in asks for Gmail, Drive, Calendar, Contacts and Tasks together, and Google's consent screen shows each with its own checkbox. Untick any you do not want to share: each connector counts as connected only when its own permission was granted, so a sign-in that granted Gmail alone shows Gmail connected and the other four not connected. To add one later, connect that service again and tick it.

Drive's permission is the full one (`drive`), not the read-only one, because the assistant can save a new Google Doc and move a file into a bin folder. The permission on its own would also allow deleting, so the limit comes from the tools, which refuse it in code: see "What the assistant can do with your files" under Google Drive. A Drive connected earlier with the read-only permission keeps working for reading, and the assistant answers a save or a move with "Reconnect Google to allow saving documents and moving files to the bin". Reconnect Google once to allow it.

### Setup (App Password — recommended)

1. **Enable 2-Factor Authentication** on your Google account:
   [Open Google Security Settings →](https://myaccount.google.com/signinoptions/two-step-verification)

2. **Generate an App Password** for "Mail":
   [Open App Passwords →](https://myaccount.google.com/apppasswords)
   - Select "Mail" as the app
   - Copy the 16-character password (e.g. `qpde kebj evhy zljc`)

3. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → your agent → Channels tab → Gmail → Reconnect
   - CLI: `uv run jarvis connect gmail_imap`
   - Enter your email address and the app password

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "App Passwords" page not available | Enable 2-Factor Authentication first |
| Login failed | Make sure you're using the app password, not your regular Google password |
| No emails syncing | Check that IMAP is enabled: [Gmail Settings → Forwarding and POP/IMAP](https://mail.google.com/mail/u/0/#settings/fwdandpop) |
| Only getting recent emails | By default, the last 500 emails are synced. Increase with `max_messages` config |

---

## Google Drive

**What it indexes:** Documents, Sheets, PDFs, and other files from your Drive.

### What the assistant can do with your files (Google sign-in)

When Drive is connected through Google sign-in, the assistant can **search** your files, **list** the most recently changed ones, **read** the text of a Google Doc, Sheet or Slides file, **save** text as a brand-new Google Doc, **add text to** or **replace a passage in** a Google Doc you can edit, and **move** one file into a bin folder.

Reading is done by `gdrive_search_files` (plain words, or Drive's own search syntax, at most 25 results), `gdrive_list_recent` (newest first, optionally one kind of file) and `gdrive_get_document`. A document is cut at 20,000 characters so a small local model can take it in. Only files in My Drive are covered; files that live in a shared drive may not be found.

`gdrive_save` creates a **new** Google Doc from the text the assistant prepared. You can name a folder that already exists to put it in; if no folder or several folders have that name, it saves nothing and says so, and it never creates a folder. It never edits, replaces or overwrites a file, even when a file with the same name exists: you simply get a second one.

`gdocs_append` adds text as a new paragraph at the end of an existing Google Doc, and `gdocs_replace` swaps one exact passage of it for another text. Both work on any Doc you can edit, including one shared with you, and ask for no approval; they refuse a file that is not a Google Doc, and a Doc you may only view ("You can view this Doc but not edit it"). `gdocs_replace` first reads the Doc and refuses unless the passage occurs exactly once, with the same letters and case, anywhere in it (body, headers, footers, footnotes, every tab); it tells the assistant to give a longer passage otherwise, so a short word can never rewrite several places. Each text is limited to 20,000 characters. Neither tool sends a request that deletes a range of text, and every edit appears in the Doc's version history (File > Version history), where you can undo it. Replacing a passage with an empty text removes that passage, and the version history is what brings it back.

`gdrive_bin` moves one file into a folder called **Assistant bin** at the top of your Drive (it creates that one folder the first time, and it is the only folder the assistant ever creates). The file leaves its previous folders, stays complete and can be moved back by hand. Folders themselves are never moved, and neither is a file someone else owns, since moving it out of a shared folder would hide it from them. To use another name, set it in `config.toml`:

```toml
[tools.gdrive]
bin_folder = "Assistant bin"
```

**Nothing is ever deleted.** The assistant cannot delete a file, empty a trash, put a file in Google's Trash, rename one, or change who can see it. The tools only create a Doc, add to or replace a passage of a Doc, and change a file's folder, and they refuse the rest in code. Like every tool they are used only when named in `[tools] enabled`.

### Setup

1. **Go to Google Cloud Console** and create a project (or use an existing one):
   [Create Project →](https://console.cloud.google.com/projectcreate)

2. **Enable the Google Drive API:**
   [Enable Drive API →](https://console.cloud.google.com/apis/library/drive.googleapis.com)

3. **Create OAuth credentials:**
   [Open Credentials →](https://console.cloud.google.com/apis/credentials)
   - Click "Create Credentials" → "OAuth 2.0 Client ID"
   - Choose "Desktop app" as the application type
   - Copy the **Client ID** and **Client Secret**

4. **Add yourself as a test user** (required while app is unverified):
   [Open OAuth Consent Screen →](https://console.cloud.google.com/apis/credentials/consent)
   - Scroll to "Test users" → click "+ Add Users"
   - Add your Gmail address (e.g. `jonsaadfalcon@gmail.com`)

5. **Add the redirect URI:**
   [Open Credentials →](https://console.cloud.google.com/apis/credentials)
   - Click your OAuth Client → Authorized redirect URIs
   - Add: `http://localhost:8789/callback`

6. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Google Drive → paste Client ID and Client Secret
   - Your browser will open Google's consent page → grant access (the assistant's tools can only read, save a new Doc and move a file to the bin, as described above)
   - You'll see "Authorization successful!" → Drive data starts syncing

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Access blocked: app has not completed verification" | Add your email as a test user (step 4 above) |
| "Error 400: redirect_uri_mismatch" | Add `http://localhost:8789/callback` as an authorized redirect URI (step 5) |
| "Error 403: access_denied" | Make sure you selected "Desktop app" when creating the OAuth client |
| Connected but 0 files | Check that you granted Drive read access in the consent screen. Try reconnecting. |
| Token expired | Access tokens expire after 1 hour. Reconnect to get a new one. (Auto-refresh coming soon.) |

---

## Google Calendar

**What it indexes:** Events, meetings, and calendar entries.

### What the assistant can do with your calendar (Google sign-in)

The assistant can **read** your events and **add** one. `calendar_get_events_today` lists today's events, `calendar_search_events` finds events by a word (from 30 days back to one year ahead, at most 25 results) and `calendar_next_meeting` gives the next event that has a start time.

`calendar_add_event` puts one event with a title, a start and an end (and optionally a description and a location) on your main calendar. A time with a date and hour such as `2026-11-03T14:00:00+01:00` makes a timed event; a bare day such as `2026-11-03` makes an all-day event. A time written without a time zone is read in your computer's zone. The event has **no guests**: the tool cannot name any and asks Google to send no notification to anyone. It cannot change or delete an existing event, and answering an invitation (accept or decline) is not offered either.

### Setup

Same as Google Drive — use the same Google Cloud project and OAuth client.

1. **Enable the Google Calendar API:**
   [Enable Calendar API →](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com)

2. Follow steps 3-6 from the Google Drive section above (same Client ID/Secret works)

### Troubleshooting

Same as Google Drive. Additionally:

| Issue | Solution |
|-------|----------|
| Only seeing primary calendar | The connector reads all calendars you have access to |
| Missing shared calendars | Shared calendars from other users may require additional permissions |

---

## Google Contacts

**What it indexes:** People, phone numbers, emails, and contact information.

### What the assistant can do with your contacts (Google sign-in)

Contacts are **read only**. `contacts_find` looks a word up in names, email addresses and organizations (at most 25 results, among your first 2,000 contacts) and `contacts_get_info` shows one contact by its id or exact email address. The assistant cannot add, change or delete a contact.

### Setup

Same as Google Drive — use the same Google Cloud project and OAuth client.

1. **Enable the People API:**
   [Enable People API →](https://console.cloud.google.com/apis/library/people.googleapis.com)

2. Follow steps 3-6 from the Google Drive section above

---

## Slack

Slack serves two purposes in OpenJarvis:

- **Data source** — indexes channel messages, DMs, and threads so your agent can search them
- **Messaging channel** — lets you DM your agent directly in Slack

We recommend creating **one Slack app** that handles both. The App Manifest below includes all scopes needed.

### Quick Setup (App Manifest — recommended)

1. **Go to [Slack App Settings →](https://api.slack.com/apps)**

2. **Create New App → "From an app manifest"** → select your workspace

3. **Paste this JSON manifest** (includes all scopes for data source + messaging):

   ```json
   {
       "display_information": { "name": "OpenJarvis" },
       "features": {
           "app_home": {
               "home_tab_enabled": true,
               "messages_tab_enabled": true,
               "messages_tab_read_only_enabled": false
           },
           "bot_user": { "display_name": "OpenJarvis", "always_online": true }
       },
       "oauth_config": {
           "scopes": {
               "bot": [
                   "channels:read", "channels:history", "channels:join",
                   "groups:read", "groups:history",
                   "im:read", "im:write", "im:history",
                   "mpim:read", "mpim:history",
                   "chat:write",
                   "users:read",
                   "app_mentions:read"
               ]
           }
       },
       "settings": {
           "event_subscriptions": { "bot_events": ["message.im"] },
           "socket_mode_enabled": true
       }
   }
   ```

4. **Review and click Create**

5. **Install the app:** Install App → Install to Workspace → Authorize

6. **Copy the Bot Token:** Go to OAuth & Permissions → copy the **Bot User OAuth Token** (`xoxb-...`)

7. **Create an App-Level Token (for DMs):**
   - Go to Basic Information → App-Level Tokens → Generate Token
   - Name it "socket" → add the `connections:write` scope → Generate
   - Copy the token (`xapp-...`)

8. **(Optional) Set the app icon:**
   - Go to Basic Information → Display Information
   - Upload the [OpenJarvis icon](https://github.com/open-jarvis/OpenJarvis/blob/main/assets/openjarvis-slack-icon.jpg)

### Required Bot Token Scopes (reference)

| Scope | Purpose |
|-------|---------|
| `channels:read` | List public channels |
| `channels:history` | Read public channel messages |
| `channels:join` | Auto-join public channels for indexing |
| `groups:read` | List private channels |
| `groups:history` | Read private channel messages |
| `im:read` | List DM conversations |
| `im:write` | Open DM conversations |
| `im:history` | Read DM history + receive DM events |
| `mpim:read` | List group DMs |
| `mpim:history` | Read group DM messages |
| `chat:write` | Send messages and responses |
| `users:read` | Look up user info |
| `app_mentions:read` | See @mentions of the bot |

**App-Level Token scope:** `connections:write` (required for Socket Mode / DMs)

### Connecting in OpenJarvis

**As a data source** (read channel messages):
- Desktop/Browser: Data Sources → Slack → paste the bot token (`xoxb-...`)
- CLI: `uv run jarvis connect slack`

**As a messaging channel** (DM your agent):
- Desktop/Browser: Data Sources → Messaging Channels → Slack → Set Up
- Enter both the **Bot Token** (`xoxb-...`) and **App Token** (`xapp-...`)
- Or: Agents → select agent → Messaging Channels → Slack → Set Up

**DM your agent:**
- In Slack, find **OpenJarvis** under Apps (or Direct Messages)
- If you don't see it: click "+" next to Direct Messages → search "OpenJarvis"
- Send a message → the agent responds in a thread

### Important Notes

- **Reinstall after scope changes:** Every time you add new scopes or change event subscriptions, you MUST reinstall the app.
- **App-Level Token vs Bot Token:** The Bot Token (`xoxb-`) is for API calls. The App Token (`xapp-`) is for Socket Mode. You need both for DMs to work.
- **Channel visibility:** The bot can only read channels it's been added to. Invite it with `/invite @OpenJarvis` in each channel you want indexed.
- **Thread replies:** If you reply in a thread, the bot sees it. New top-level messages also work.

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "not_allowed_token_type" | Use the **Bot** token (`xoxb-...`), not a user token (`xoxp-`) or session token (`xoxe-`) |
| "Sending messages to this app has been turned off" | Go to App Home → enable "Messages Tab" → check "Allow users to send messages from the messages tab" |
| Bot doesn't respond to DMs | Make sure Socket Mode is enabled, `message.im` event is subscribed, and the app was reinstalled after changes |
| "missing_scope" error | Add the missing scope in OAuth & Permissions → Reinstall the app |
| Bot not visible in Slack | Go to Install App → Reinstall to Workspace |
| No messages found (data source) | The bot can only see channels it's been added to. Invite it: `/invite @OpenJarvis` in the channel |
| Socket Mode connects but no events received | Verify `message.im` is in the manifest's `bot_events`, reinstall the app |

---

## Notion

**What it indexes:** Pages, databases, and their content.

The connector uses the pinned Notion API version `2022-06-28`. Database sync
reads every row-results page and refreshes rows during incremental syncs.
Databases with multiple data sources require Notion's newer data-source API;
that migration is separate from this connector's current database support.
See [Notion's API upgrade guide](https://developers.notion.com/guides/get-started/upgrade-guide-2025-09-03).

### Setup

1. **Create an internal integration:**
   [Open Notion Integrations →](https://www.notion.so/profile/integrations)
   - Click "New integration"
   - Name it (e.g. "OpenJarvis")
   - Select your workspace
   - Copy the **Internal Integration Secret** (starts with `ntn_`)

2. **Share pages with your integration:**
   - Open any Notion page you want indexed
   - Click "..." (top right) → "Connections" → find your integration → click it
   - Repeat for each page or database

3. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Notion → paste the token
   - CLI: `uv run jarvis connect notion`

### Troubleshooting

| Issue | Solution |
|-------|----------|
| 0 pages found | You must explicitly share pages with the integration (step 2). The integration can only see pages you've connected. |
| Missing database content | Share the database page itself, not just individual entries |
| Token expired | Notion integration tokens don't expire. If it stops working, regenerate at the integrations page. |

---

## Granola

**What it indexes:** AI meeting notes and transcripts from the Granola app.

### Setup

1. **Open the Granola desktop app** → Settings → API
2. **Copy your API key** (starts with `grn_`)
3. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Granola → paste the key
   - CLI: `uv run jarvis connect granola`

### Troubleshooting

| Issue | Solution |
|-------|----------|
| No API key in settings | Granola API is available on Business and Enterprise plans |
| 0 meeting notes | Check that you have meetings recorded in Granola |

---

## Apple Notes

**What it indexes:** Notes from the macOS Notes app.

### Setup (automatic)

1. **Grant Full Disk Access** to your terminal app:
   - Open System Settings → Privacy & Security → Full Disk Access
   - Enable access for Terminal, iTerm, Warp, or the OpenJarvis desktop app

2. Apple Notes is detected automatically when Full Disk Access is granted

OpenJarvis searches an indexed snapshot rather than querying Notes.app live.
After creating notes, open **Data Sources** and click **Re-sync** on Apple Notes
before searching for the new content.

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Not connected" despite Full Disk Access | Restart your terminal app after granting access |
| Notes content is garbled | Some very old notes may have encoding issues. Most notes should be clean. |
| New notes are missing | In **Data Sources**, click **Re-sync** on Apple Notes to refresh the index. |
| Missing notes | Only notes stored locally or in iCloud are indexed. Notes in third-party accounts (Gmail, Exchange) may not appear. |

---

## iMessage

**What it indexes:** Text messages from the macOS Messages app.

### Setup (automatic)

Same as Apple Notes — requires Full Disk Access.

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Not connected" | Grant Full Disk Access (see Apple Notes above) |
| Very slow sync | iMessage databases can be large (50K+ messages). First sync may take 10-30 seconds. |
| Missing recent messages | Messages sync from the local database. If Messages.app hasn't synced from iCloud yet, recent messages may be missing. |

---

## Email (IMAP): drafts

Any mailbox connected as **Email (IMAP)** (GMX, Fastmail, a self-hosted server, ...) can receive drafts from the assistant through the `imap_draft` tool: recipients, subject, plain-text body and optional file attachments (local paths, 20 MB in total). The draft is saved with the `\Draft` flag in the folder the server marks as Drafts (SPECIAL-USE `\Drafts`, whatever its language: "Entwürfe", "Brouillons", ...). Nothing is sent: the tool only logs in, lists folders and appends the message, and it never speaks SMTP. You open the draft in your mail client, review it and send it yourself. Like `gmail_draft`, it asks you first when a recipient is neither typed by you nor in your contacts.

**Setup (once):** connect the mailbox in the Channels tab (Agents, Channels, Email (IMAP): address, an app password or IMAP password, and for GMX host `imap.gmx.com`, port 993, security TLS; IMAP access must be switched on in the provider's mail settings), then add `"imap_draft"` to `[tools] enabled` in `config.toml`, because a configured list replaces the defaults. With several mailboxes connected, the assistant passes the `account` address to pick one.

---

## Outlook / Microsoft 365

**What it indexes:** Email messages via IMAP.

### Setup

1. **Enable 2-Factor Authentication** on your Microsoft account:
   [Open Microsoft Security →](https://account.microsoft.com/security)

2. **Generate an App Password:**
   - Go to Security → Advanced security options → App passwords
   - Create a new app password

3. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Outlook → enter email + app password
   - CLI: `uv run jarvis connect outlook`

### Troubleshooting

| Issue | Solution |
|-------|----------|
| Login failed | Use the app password, not your regular Microsoft password |
| "Authentication failed" | Some Microsoft 365 organizations disable IMAP. Check with your IT admin. |
| Only getting Inbox | Currently only the Inbox folder is synced |

---

## Obsidian

**What it indexes:** Markdown files from your Obsidian vault.

### Setup

1. Find your Obsidian vault folder (the folder containing the `.obsidian` directory)
2. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Obsidian → paste the vault path
   - CLI: `uv run jarvis connect obsidian --path /path/to/vault`

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Not connected" | Double-check the path exists and contains a `.obsidian` folder |
| Missing files | Only `.md`, `.markdown`, and `.txt` files are indexed. Binary files and images are skipped. |
| Slow sync for large vaults | Vaults with 1000+ files may take a minute to sync |

---

## Dropbox

**What it indexes:** Files and documents from your Dropbox.

### Setup

1. **Create a Dropbox app:**
   [Open Dropbox App Console →](https://www.dropbox.com/developers/apps/create)
   - Choose "Scoped access" → "Full Dropbox"

2. **Set permissions:**
   - Under Permissions tab, enable `files.metadata.read` and `files.content.read`

3. **Generate an access token:**
   - Go to Settings tab → "Generated access token" → Generate

4. **Connect in OpenJarvis:**
   - Desktop/Browser: Agents → Channels tab → Dropbox → paste the token
   - CLI: `uv run jarvis connect dropbox`

### Troubleshooting

| Issue | Solution |
|-------|----------|
| "Invalid access token" | Dropbox short-lived tokens expire after 4 hours. Generate a new one. |
| Missing files | Check that you enabled the correct permissions (step 2) |

---

## General Troubleshooting

### All connectors

| Issue | Solution |
|-------|----------|
| "Connected — no data synced yet" | The connector authenticated but hasn't synced. Try running `uv run jarvis deep-research-setup --skip-chat` to trigger a sync. |
| Data seems stale | Connectors sync on demand. Run the setup command or click "Reconnect" to re-sync. |
| Want to reset a connector | Click "Reconnect" in the Channels tab, or delete the credential file at `~/.openjarvis/connectors/{connector}.json` |

### Where credentials are stored

All credentials are saved locally at `~/.openjarvis/connectors/` with file permissions `0600` (owner-only read/write). No credentials are sent to any server — everything stays on your device.

```
~/.openjarvis/connectors/
├── gmail_imap.json    # Gmail email + app password
├── gdrive.json        # Google Drive OAuth tokens
├── gcalendar.json     # Google Calendar OAuth tokens
├── gcontacts.json     # Google Contacts OAuth tokens
├── slack.json         # Slack bot token
├── notion.json        # Notion integration token
├── granola.json       # Granola API key
├── outlook.json       # Outlook email + app password
└── dropbox.json       # Dropbox access token
```

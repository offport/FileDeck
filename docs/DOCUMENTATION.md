# FileDeck: full documentation

The [README](../README.md) covers installing and everyday use. This page is the reference.

- [Features](#features)
- [Starting the server](#starting-the-server)
- [Sign-in](#sign-in)
- [Using it on a network](#using-it-on-a-network)
- [Security model](#security-model)
- [Keyboard and touch](#keyboard-and-touch)
- [Themes](#themes)
- [Files and data](#files-and-data)
- [Troubleshooting](#troubleshooting)
- [Tests](#tests)
- [Embedding in another page](#embedding-in-another-page)
- [HTTP interface](#http-interface)

## Features

| Area | What it does |
|---|---|
| Browse | Folder tree, breadcrumbs, list and grid views, sort by name, date, size or type. The browser's Back and Forward buttons move between folders, and the address can be bookmarked. |
| Places | Without `--root`, the sidebar lists Home and every drive, and you can switch between them. |
| Search | Matches file and folder names below the folder you are in. Stops after 800 matches or 40,000 entries scanned and says when it did. |
| Preview | Pictures (including SVG), video and audio with seeking, PDF, and text or code up to 512 KB. Arrow keys step through the previewable files in the folder. Grid view shows picture thumbnails. |
| Upload | Button or drag-and-drop from the desktop, several files at once, with progress and Cancel. A name that already exists gets a number added; nothing is overwritten. |
| Organise | New folder, rename, copy, cut and paste, drag onto a folder in the list or the tree, delete. |
| Delete | On Windows, to the Recycle Bin. Elsewhere, or with `--permanent-delete`, for good. The confirmation says which. |
| Download | One file directly. A folder or a selection as a zip. |
| Marks | Star items and give them one of five colour tags. The Starred list and each tag list show what you marked under the current place. Marks follow renames and moves made in FileDeck. |
| Recent | The 60 most recently changed files under the current place. |
| Checks | SHA-256 of a file and total size of a folder, worked out when you ask. |
| Status bar | Item count and total size of the folder, the selection, and free disk space. |

![The preview: a picture opened over the list, with previous, next, download and close](screenshots/viewer.png)

## Starting the server

```
python server.py [options]
```

| Option | Default | What it does |
|---|---|---|
| `--host ADDRESS` | `127.0.0.1` | Address to listen on. `127.0.0.1` is this machine only; `0.0.0.0` is every network interface. |
| `--port N` | `8095` | Port to listen on. |
| `--root FOLDER` | home folder | Confine everything to one folder. Without it, FileDeck starts in your home folder and lists Home and the drives as places. |
| `--places` / `--no-places` | on without `--root`, off with it | Allow or forbid switching to Home and the drives. |
| `--auth` | off on this machine | Require the password even on this machine. |
| `--no-auth` | | No password even when listening on the network. Prints a warning. |
| `--set-password` | | Ask for a password, store its hash, exit. |
| `--clear-password` | | Delete the stored hash, exit. |
| `--read-only` | off | Browsing, previews and downloads only. Stars and tags are also off. |
| `--permanent-delete` | off | Delete for good instead of using the Recycle Bin. |
| `--max-upload-mb N` | `4096` | Largest single upload. `0` removes the limit. |
| `--session-hours N` | `12` | Sign out after this long without a request. |
| `--cert FILE --key FILE` | | Serve https with this certificate and private key (PEM). |
| `--allow-host NAME` | | Extra host name the server answers to. Repeatable. |
| `--quiet` | off | Do not print sign-ins and changes to the terminal. |

What the terminal shows at start-up: the address, the root and whether places are on, whether changes are
allowed and where deletes go, and whether sign-in is required and where the password came from.

While it runs it prints one line per sign-in, failed sign-in, sign-out, upload and change, with the time and
the address it came from. File contents and passwords are never printed.

Environment variables:

| Variable | Use |
|---|---|
| `FILEDECK_PASSWORD` | The password for this run. Takes priority over a stored one. |
| `FILEDECK_DATA` | Folder for `filedeck-marks.json` and `filedeck-auth.json`. Default: next to `server.py`. |

## Sign-in

Sign-in is **off** when the server listens only on this machine and **on** when it listens on the network.
`--auth` and `--no-auth` override that in either direction.

Where the password comes from, in order:

1. The `FILEDECK_PASSWORD` environment variable. Suited to a service or a container. A password is never
   accepted as a command-line argument, because other programs on the machine can read command lines.
2. The hash stored by `--set-password` (12 characters minimum).
3. Otherwise a random password is generated for that run and printed in the terminal.

There is one password and no user names. Everyone who has it can do whatever the server allows.

To change the password, run `--set-password` again and restart the server. Restarting signs everyone out.

## Using it on a network

```
python server.py --host 0.0.0.0
```

Find the computer's address (`ipconfig` on Windows, `ip addr` on Linux, System Settings on macOS) and open
`http://<address>:8095/` on the other device. The computer's firewall must allow incoming connections to the
port; Windows asks the first time.

On a phone you can add the page to the home screen from the browser's menu so that it opens like an app.

**Encryption.** By default the connection is plain http: the password and the files are readable by anyone
who can watch the network traffic. That is acceptable on the machine itself and on a home network you trust.
For anything else, use one of:

- `--cert` and `--key` with a certificate the other devices trust. The session cookie is then marked `Secure`
  and browsers are told to insist on https.
- A VPN such as WireGuard or Tailscale between the devices, with FileDeck listening on the VPN address.
- An https reverse proxy (Caddy, nginx) in front of FileDeck on `127.0.0.1`. Add the public name with
  `--allow-host`.

Do not expose FileDeck to the open internet over plain http.

## Security model

FileDeck lets a browser read and change files, so it is built to refuse by default.

### Sign-in and sessions

- The password is stored only as a salted scrypt hash (N=32768, r=8, p=1) in `filedeck-auth.json`.
- Five wrong passwords from one address lock that address out for 30 seconds, doubling each time up to
  15 minutes. Forty wrong passwords in five minutes from any addresses pause all sign-ins for a minute.
  Only one password check runs at a time.
- A session is a random 256-bit token in a cookie marked `HttpOnly` and `SameSite=Strict`, and `Secure` over
  https. The server keeps only a SHA-256 of the token, in memory.
- Sessions end after `--session-hours` without use, after 7 days regardless, on Sign out, and when the
  server restarts. At most 64 sessions exist at once.
- Before sign-in the server serves the page shell, two icons and the manifest. It serves no file names,
  folder lists or file contents.

### Requests from other websites

- Every change must carry an `X-FileDeck` header. A page on another site cannot send it without the browser
  first asking this server for permission, and the server never grants it.
- Signed-in sessions must also send a per-session token (`X-CSRF-Token`) that only FileDeck's own page knows.
- A request whose `Origin` is a different site is refused.
- A request addressed to a host name the server does not recognise is refused. This stops DNS rebinding,
  where a hostile site points its own name at your machine. Recognised: `localhost`, the computer's own
  name, any IP address, and names added with `--allow-host`.
- Changes are accepted only as JSON, and uploads only with a stated length.

### Files

- Every path is checked as written and again with links resolved. Neither `..`, an absolute path, nor a
  symlink or junction leads out of the root.
- Files from your folders never run as pages on FileDeck's address:
  - pictures, video, audio and PDF are sent with their real type;
  - HTML, scripts and other text are sent as plain text;
  - SVG is drawn inside a sandbox, so scripts in it do not run;
  - everything else is sent as a download.
- The app's page runs under a Content-Security-Policy that allows only its own script (by a one-time
  nonce), no outside resources, and framing only by the same site.
- Only the page, two icons and the manifest are served from the program's folder. The code, the password
  hash and the marks file cannot be fetched.
- Names are validated: no path separators, control characters, trailing dots or reserved device names.
- An upload is written to a temporary file in the destination folder and moved into place only when it has
  arrived whole. A cancelled or broken upload leaves nothing behind.
- The root itself cannot be renamed, moved or deleted, and a folder cannot be moved or copied into itself.

### Limits you should know

- **No encryption unless you add it** (see above).
- **One user.** Use `--read-only` and `--root` to limit what the password unlocks.
- **Places are one setting for the whole server.** If one browser switches from Home to a drive, every
  browser sees the drive.
- **Recycle Bin.** Windows deletes for good when the bin cannot hold an item: very large files, network
  drives, and removable drives without a bin.
- **Zip downloads** are built in a temporary file on the server before they are sent, so a very large
  selection needs that much free space in the system's temporary folder.
- **Embedded use** relies on the hosting page for sign-in (see below).

## Keyboard and touch

| Do this | To |
|---|---|
| Double-click, or Enter | Open a folder or preview a file |
| Space | Preview the selected file |
| Arrow keys | Move the selection; in the preview, go to the previous or next file |
| Ctrl-click, Shift-click, Ctrl+A | Select several |
| Ctrl+C, Ctrl+X, Ctrl+V | Copy, cut, paste into the open folder |
| F2 | Rename |
| Delete | Delete the selection (asks first) |
| Backspace | Up one folder |
| `/` | Jump to search |
| Escape | Close the menu, preview or dialog; clear the selection |
| Right-click, or the `···` button on a row | The full menu for an item |
| Right-click on empty space | New folder, upload, paste, select all |
| Phone: tap | Open a folder; show a file's details |
| Phone: press and hold, or the Select button | Start selecting several |
| Phone: Done | Finish selecting or close the details |

After Copy or Cut, a **Paste here** button appears in the toolbar; open the destination folder and press it.

## Themes

HUD, Windows, macOS and Ubuntu, chosen from the button at the top right or on the sign-in screen. The choice
is remembered in that browser. HUD is always dark. The other three follow the device's light or dark setting.

Each theme is a block of CSS variables at the top of `index.html` (colours, corner radius, fonts, folder
colour). To add one, copy a block, give it a new `data-theme` name and add the name to the `THEMES` list in
the script and to the short list in the `<head>`.

## Files and data

```
server.py              the server and every file operation
index.html             the whole interface: markup, styles and script
manifest.webmanifest   lets a phone add FileDeck to its home screen
icon-192.png, icon-512.png
tests/test_server.py   end-to-end tests of the server
docs/                  this page and the screenshots
```

Created at run time next to `server.py`, or in `FILEDECK_DATA`, and ignored by git:

| File | Holds |
|---|---|
| `filedeck-marks.json` | Stars and colour tags, by full path. |
| `filedeck-auth.json` | The password hash, if you used `--set-password`. |

In the browser, FileDeck remembers the theme, the view and the sort order in local storage. Nothing else
is kept there.

## Troubleshooting

**"Port 8095 is already in use."** Another program has the port. Close it, or pick another port:
`python server.py --port 8200`.

**The page says "This address is not allowed for this server."** You reached FileDeck by a name it does not
recognise. Use the IP address, or start it with `--allow-host that.name`.

**The phone cannot connect.** Check that both devices are on the same network, that you used
`--host 0.0.0.0`, that you typed `http://` and the port, and that the computer's firewall allows the port.

**"Too many attempts."** Wait for the time shown. Restarting the server also clears the lockout.

**I forgot the password.** Run `python server.py --set-password` again, then restart the server.

**Copy path or the SHA-256 did not land on the clipboard.** Browsers allow clipboard access only on
`127.0.0.1` or over https. On plain http from another device, FileDeck shows the text for you to copy by hand.

**A folder shows "access denied".** The account running the server is not allowed to read it.

**An upload fails at once with a size message.** It is over `--max-upload-mb`.

## Tests

```
python -m unittest discover -s tests -v
```

Each test class starts its own server on a scratch folder and a free port and talks to it over HTTP. Nothing
outside the scratch folder is written. Covered:

- listing, search, tree, hash, text preview
- downloads, byte ranges, HEAD, zip tickets (one use only)
- upload (including non-ASCII names and name clashes), new folder, rename, copy, move, delete
- stars and tags following renames and deletes
- path escapes, link escapes, bad names
- forged and cross-site requests, unknown host names, the static-file allow-list
- files from the folder never served as pages
- sign-in, the session cookie, the per-session token, sign-out, lockout, the stored hash
- read-only mode, confined root, places, start-up defaults and flag conflicts
- embedded use

## Embedding in another page

Another local program can import `server.py`, serve its `Handler` on a loopback port and reverse-proxy to it:

```python
import importlib.util
spec = importlib.util.spec_from_file_location("filedeck_server", "path/to/FileDeck/server.py")
filedeck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(filedeck)
server = filedeck.ThreadingHTTPServer(("127.0.0.1", 8105), filedeck.Handler)
```

Used this way, without `main()`:

- there is no sign-in, and the `Host` and `Origin` checks are off, because the program in front is the one
  facing the browser and must do its own access control;
- the `X-FileDeck` header is still required on every change;
- the root is the home folder and places are on, unless you set `filedeck.ROOT` and `filedeck.CONFIG`.

The page uses absolute paths beginning `"/api/` and `"/raw`; a proxy that mounts FileDeck under a prefix
must rewrite those two in the HTML. Inside a frame the page reports its height and forwards wheel events to
the parent with `postMessage`.

## HTTP interface

All paths in parameters are relative to the current root. Reads are `GET`. Changes are `POST` with a JSON
body, the `X-FileDeck: 1` header and, when signed in, `X-CSRF-Token`.

| Method and path | Purpose |
|---|---|
| `GET /api/session` | Whether sign-in is required and done; settings and the session token once signed in. |
| `POST /api/login` `{password}` | Sign in. Sets the session cookie. |
| `POST /api/logout` | Sign out. |
| `GET /api/list?path=` | Contents of a folder, with breadcrumbs and free space. |
| `GET /api/tree?path=` | Sub-folders, for the tree. |
| `GET /api/search?q=&path=` | Names containing `q` below `path`. |
| `GET /api/smart?kind=recent\|starred\|tag&tag=` | The Recent, Starred and tag lists. |
| `GET /api/marks` | Counts for the sidebar. |
| `GET /api/roots` | Home and the drives, when places are on. |
| `POST /api/setroot` `{root}` | Switch to Home or a drive. |
| `GET /api/preview?path=` | Text of a file, up to 512 KB. |
| `GET /api/hash?path=` | SHA-256 of a file. |
| `GET /api/dirsize?path=` | Total size and counts for a folder. |
| `GET /api/inline?path=`, `GET /raw?path=` | A file for viewing, with byte ranges. |
| `GET /api/download?path=` | A file as a download. |
| `POST /api/zip` `{paths}` then `GET /api/zip?ticket=` | A zip of the paths. The ticket works once, for two minutes. |
| `POST /api/upload?path=&name=` | Upload; the request body is the file. |
| `POST /api/mkdir` `{path, name}` | New folder. |
| `POST /api/rename` `{path, name}` | Rename. |
| `POST /api/copy`, `/api/move` `{paths, dest_dir}` | Copy or move. Answers with what was done and what failed. |
| `POST /api/delete` `{paths}` | Delete. |
| `POST /api/mark` `{path, starred, tag}` | Set or clear a star or tag. |

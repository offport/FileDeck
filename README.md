# FileDeck

A file manager for your own machine that runs in the browser. One Python file and one HTML page, standard
library only: nothing to install, nothing to build.

Start it on a computer, then use that computer's files from the same machine, or from a phone or another
computer on your network, with or without a password.

![FileDeck in the HUD theme: a folder list, the folder tree and the details of a selected file](docs/screenshots/hud.png)

## What it does

- **Browse** with a folder tree, breadcrumbs, list and grid views, sorting, and the browser's Back button.
- **Search** file and folder names below the folder you are in.
- **Preview** pictures, video, audio, PDF and text without leaving the page. Arrow keys step through a folder.
- **Change things**: upload (with progress), new folder, rename, copy, cut and paste, drag onto a folder, delete.
  On Windows, delete goes to the Recycle Bin.
- **Download** one file, or any selection or folder as a zip.
- **Keep track**: star items, give them one of five colour tags, and open the Recent, Starred and tag lists.
- **Check a file**: SHA-256 on demand, folder sizes on demand.
- **Four themes**, switched from the button at the top right and remembered per browser:
  HUD, Windows, macOS and Ubuntu. The last three follow the device's light or dark setting.
- **Phone layout**: the sidebar becomes a drawer, details become a sheet, menus rise from the bottom,
  and a Select switch (or a long press) picks several items.

| Windows | macOS | Ubuntu |
|---|---|---|
| ![Windows theme, grid view with picture thumbnails](docs/screenshots/windows.png) | ![macOS theme with the right-click menu open](docs/screenshots/macos.png) | ![Ubuntu theme showing search results](docs/screenshots/ubuntu.png) |

<p>
<img src="docs/screenshots/phone-list.png" width="190" alt="Phone: the file list">
<img src="docs/screenshots/phone-details.png" width="190" alt="Phone: the details sheet for a selected file">
<img src="docs/screenshots/phone-menu.png" width="190" alt="Phone: the actions menu for one file">
<img src="docs/screenshots/phone-select.png" width="190" alt="Phone: several items selected with the action bar">
</p>

![The preview: a picture opened over the list, with previous, next, download and close](docs/screenshots/viewer.png)

The screenshots show a folder of made-up sample files.

## Run it

Python 3.9 or newer.

```
python server.py
```

Open http://127.0.0.1:8095/. That is the simplest mode: this machine only, no password, starting in your
home folder with Home and the drives listed as places.

### With a password

```
python server.py --set-password        # once: asks for a password and stores its hash
python server.py --auth                # from then on
```

![The sign-in screen](docs/screenshots/sign-in.png)

If you start with `--auth` and have not stored a password, FileDeck makes one up for that run and prints it
in the terminal. You can also pass one in the `FILEDECK_PASSWORD` environment variable, which is the
convenient way for a service or a container; it is never accepted on the command line, where other programs
could read it.

### From other devices

```
python server.py --host 0.0.0.0
```

Listening on the network turns sign-in on by itself. Open `http://<this-computer's-address>:8095/` on the
other device. To allow it without a password you have to say so with `--no-auth`, and FileDeck prints a
warning when you do.

### Options

| Option | What it does |
|---|---|
| `--host ADDRESS` | Address to listen on. Default `127.0.0.1` (this machine only). `0.0.0.0` for the network. |
| `--port N` | Default 8095. |
| `--root FOLDER` | Confine everything to one folder. Without it: your home folder, with Home and the drives as places. |
| `--places` / `--no-places` | Allow or forbid switching to Home and the drives, whatever `--root` says. |
| `--auth` / `--no-auth` | Force sign-in on or off. Default: off on this machine, on when listening on the network. |
| `--set-password` | Store a password (hashed) for later runs, then exit. |
| `--clear-password` | Delete the stored password, then exit. |
| `--read-only` | Browse, preview and download only. |
| `--permanent-delete` | Delete for good instead of using the Recycle Bin. |
| `--max-upload-mb N` | Largest upload accepted. Default 4096; 0 for no limit. |
| `--session-hours N` | Sign out after this long without activity. Default 12. |
| `--cert FILE --key FILE` | Serve https with this certificate. |
| `--allow-host NAME` | Extra host name the server may be reached by (see below). |
| `--quiet` | Do not print sign-ins and changes to the terminal. |

## Security

FileDeck gives a browser the ability to read and change files, so it is built to refuse by default.

**Sign-in**

- One password. It is stored only as a salted scrypt hash (in `filedeck-auth.json`), never in plain text.
- Sign-in is on by default whenever the server listens beyond this machine.
- Five wrong passwords from one address lock that address out for 30 seconds, doubling up to 15 minutes.
  A flood of wrong passwords from many addresses pauses all sign-ins for a minute.
- A session is a random token in a cookie marked `HttpOnly` and `SameSite=Strict` (and `Secure` over https).
  The server keeps only a hash of it. Sessions end after 12 hours without use, after 7 days regardless,
  on Sign out, and when the server restarts.
- Until you sign in, the server serves the page shell, the icons and nothing else: no file names, no file
  contents, no folder lists.

**Requests from other websites**

- Every change needs a header that a page on another site cannot send without the browser asking this
  server's permission, which it never grants. Signed-in sessions also need a per-session token.
- Requests whose `Origin` is another site are refused. So are requests addressed to a host name the server
  does not recognise, which stops a hostile site from pointing its own name at your machine (DNS rebinding).
  If you reach FileDeck by a name of your own, add it with `--allow-host files.example.lan`.

**Files**

- Every path is checked twice: as written, and with links resolved. Neither `..` nor a symlink or junction
  leads out of the root.
- Files from your folders are never served as pages on FileDeck's own address. HTML and scripts are shown as
  plain text, SVG is sandboxed, and anything unknown is sent as a download. The app's own page runs under a
  Content-Security-Policy that allows only its own script.
- The server serves its page, two icons and the manifest. Its own code, the password hash and the marks file
  cannot be fetched.
- Names are validated (no path separators, control characters or reserved device names).
  Uploads are streamed to a temporary file and moved into place only when complete.

**What it does not do**

- **No encryption unless you add it.** Over plain http the password and your files cross the network
  readable. That is acceptable on this machine and on a home network you trust. For anything else use
  `--cert/--key`, a VPN such as WireGuard or Tailscale, or an https reverse proxy. Do not put it on the open
  internet over plain http.
- **One user.** Everyone who has the password can do everything the server allows. Use `--read-only` and
  `--root` to limit what that is.
- The place switch (Home and drives) is one setting for the whole server, not per browser.
- With the Recycle Bin, Windows deletes files for good when the bin cannot hold them (very large files,
  network drives, removable drives without a bin).

## Keyboard and touch

| Do this | To |
|---|---|
| Double-click, or Enter | Open a folder or preview a file |
| Space | Preview the selected file |
| Arrow keys | Move the selection; step through files in the preview |
| Ctrl-click, Shift-click, Ctrl+A | Select several |
| Ctrl+C, Ctrl+X, Ctrl+V | Copy, cut, paste into the open folder |
| F2, Delete | Rename, delete |
| Backspace | Up one folder |
| `/` | Jump to search |
| Right-click, or the `···` button on a row | Everything else |
| Phone: tap | Open a folder; show a file's details |
| Phone: long press, or the Select button | Start selecting several |

## Files

```
server.py              the server and every file operation
index.html             the whole interface: markup, styles and script
manifest.webmanifest   lets a phone add FileDeck to its home screen
icon-192.png, icon-512.png
tests/test_server.py   end-to-end tests of the server
docs/screenshots/
```

Created at run time, next to `server.py` (or in the folder named by the `FILEDECK_DATA` environment variable),
and ignored by git:

```
filedeck-marks.json    stars and colour tags
filedeck-auth.json     the password hash, if you used --set-password
```

## Tests

```
python -m unittest discover -s tests -v
```

Each test class starts its own server on a scratch folder and a free port, then talks to it over HTTP. The
suite covers browsing, uploads, downloads with ranges, zip, rename/copy/move/delete, stars and tags, and the
security rules above: path and link escapes, forged and cross-site requests, unknown host names, sign-in,
the session cookie, lockout after wrong passwords, read-only mode and the start-up defaults.

## Embedding

Another local page can import `server.py`, serve its `Handler` on a loopback port and proxy to it. Used that
way the module does not ask for a password or check the `Host` and `Origin` headers itself, because the page
in front of it is the one facing the browser; the header required on every change still applies. Inside a
frame, FileDeck reports its height and forwards wheel events to the parent page.

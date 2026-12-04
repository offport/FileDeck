# FileDeck

A file manager for your own computer that opens in a web browser.

Start it on a computer and you can browse, preview, upload, download and organise that computer's files,
from the same machine or from a phone or laptop on your network. It can ask for a password or not, as you
choose when you start it.

![FileDeck showing a folder, the folder tree and the details of a selected file](docs/screenshots/hud.png)

## What you get

- Folders in a list or a grid, with search, sorting and a folder tree
- Previews of pictures, video, audio, PDF and text
- Upload, new folder, rename, copy, move and delete
- Download a file, or a whole folder or selection as a zip
- Stars and colour tags to find things again
- Four looks to choose from: HUD, Windows, macOS and Ubuntu
- A layout made for phones as well as desktops

**Windows look**, with a folder of pictures shown as a grid:

![Windows look: a folder of pictures as a grid of thumbnails, one selected](docs/screenshots/windows.png)

**macOS look**, with the right-click menu for a file:

![macOS look: the right-click menu open on a file](docs/screenshots/macos.png)

**Ubuntu look**, searching every folder for "report":

![Ubuntu look: search results, with a preview of the selected file](docs/screenshots/ubuntu.png)

**A picture opened from the list.** The arrows step through the folder:

![A picture opened in the preview](docs/screenshots/viewer.png)

**On a phone**: a folder as a list, pictures as a grid, and several items selected:

<p>
<img src="docs/screenshots/phone-list.png" width="270" alt="Phone: a folder as a list">
<img src="docs/screenshots/phone-grid.png" width="270" alt="Phone: pictures as a grid">
<img src="docs/screenshots/phone-select.png" width="270" alt="Phone: several items selected, with the actions for them">
</p>

The screenshots show made-up sample files.

## Install

FileDeck needs [Python](https://www.python.org/downloads/) 3.9 or newer and nothing else.

1. Install Python if you do not have it. On Windows, tick "Add python.exe to PATH" in the installer.
2. Download this repository (the green **Code** button, then **Download ZIP**) and unzip it, or clone it:

   ```
   git clone https://github.com/offport/FileDeck.git
   ```

There is nothing to build and no packages to install.

## Use

Open a terminal in the FileDeck folder and run:

```
python server.py
```

Then open **http://127.0.0.1:8095/** in your browser. Press Ctrl+C in the terminal to stop it.

Started this way, FileDeck works only on this computer and does not ask for a password.

### With a password

Choose a password once:

```
python server.py --set-password
```

Then start FileDeck with sign-in turned on:

```
python server.py --auth
```

<img src="docs/screenshots/sign-in.png" width="520" alt="The sign-in screen">

### From your phone or another computer

```
python server.py --host 0.0.0.0
```

On the other device, open `http://<this computer's address>:8095/`. Both devices must be on the same network.
Started this way, FileDeck always asks for the password.

Use this on a network you trust, such as your home Wi-Fi. The connection is not encrypted unless you set
that up; the full documentation explains how.

### Share only one folder

```
python server.py --root "D:/Shared"
```

Add `--read-only` to allow looking and downloading but no changes.

### Finding your way around

- **Open** a folder with a double-click (one tap on a phone). Double-click a file to preview it.
- **Right-click** an item, or use the `···` button on its row, for everything you can do with it.
- **Select several** with Ctrl-click or Shift-click. On a phone, press and hold, or use the Select button.
- **Change the look** with the button at the top right. Sign out is in the same menu.
- **Upload** with the Upload button, or drag files from your desktop onto the list.

## More

[Full documentation](docs/DOCUMENTATION.md): every start-up option, the security model, keyboard shortcuts,
troubleshooting, tests and embedding.

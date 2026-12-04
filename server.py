#!/usr/bin/env python3
"""FileDeck - a file manager for this machine, served to the browser.

Standard library only. Browse, search, a lazy folder tree, smart lists (recent,
starred, colour tags), upload, new folder, rename, move, copy, delete, SHA-256,
previews, media with seeking, and single or zip download.

    python server.py                     # http://127.0.0.1:8095, this machine only, no sign-in
    python server.py --auth              # the same, behind a password
    python server.py --host 0.0.0.0      # on the network: sign-in is required by default
    python server.py --set-password      # store a password (hashed) for later runs
    python server.py --root "D:/Share"   # confine browsing to one folder

Run `python server.py --help` for every option. The README covers the security model.
"""

import argparse
import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote

VERSION = "2.0"
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.abspath(os.path.expanduser("~"))
ROOT = HOME
DATA_DIR = os.environ.get("FILEDECK_DATA") or HERE      # where the marks and the password hash are kept
MARKS_FILE = os.path.join(DATA_DIR, "filedeck-marks.json")
AUTH_FILE = os.path.join(DATA_DIR, "filedeck-auth.json")
STATIC = {"icon-192.png": "image/png", "icon-512.png": "image/png",
          "manifest.webmanifest": "application/manifest+json"}

TAG_VALUES = {"red", "amber", "green", "blue", "purple"}
PREVIEWABLE = {
    "md", "txt", "log", "csv", "tsv", "json", "yaml", "yml", "toml", "ini", "cfg",
    "conf", "xml", "sql", "sh", "bash", "zsh", "ps1", "bat", "py", "js", "mjs", "ts",
    "tsx", "jsx", "css", "scss", "go", "rs", "java", "rb", "php", "c", "h", "cpp",
    "cs", "swift", "kt", "pl", "r", "lua", "vue", "svelte", "env", "gitignore", "dockerfile",
    "html", "htm", "svg",
}
# Types a browser may render in place. Everything else is sent as plain text or as a download,
# so a file in the browsed folder can never run as a page on this origin.
INLINE_TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "webp": "image/webp", "bmp": "image/bmp", "avif": "image/avif", "ico": "image/x-icon",
    "pdf": "application/pdf",
    "mp4": "video/mp4", "webm": "video/webm", "ogv": "video/ogg", "mov": "video/quicktime", "m4v": "video/mp4",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "m4a": "audio/mp4", "flac": "audio/flac",
    "opus": "audio/ogg", "aac": "audio/aac",
}
CATEGORIES = {
    "image": {"png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico", "avif", "tif", "tiff", "heic"},
    "video": {"mp4", "webm", "mov", "mkv", "avi", "ogv", "wmv", "flv", "m4v"},
    "audio": {"mp3", "wav", "ogg", "flac", "m4a", "aac", "wma", "opus"},
    "document": {"pdf", "doc", "docx", "rtf", "odt", "txt", "md", "csv", "tsv",
                 "xls", "xlsx", "ppt", "pptx", "epub", "pages"},
    "code": {"py", "js", "mjs", "ts", "tsx", "jsx", "html", "htm", "css", "scss", "json",
             "yaml", "yml", "toml", "xml", "go", "rs", "java", "c", "h", "cpp", "cs", "rb",
             "php", "sh", "bash", "ps1", "bat", "sql", "swift", "kt", "lua", "vue", "svelte", "ini"},
    "archive": {"zip", "tar", "gz", "tgz", "7z", "rar", "bz2", "xz", "zst", "iso", "dmg"},
    "disk": {"raw", "mem", "lime", "dmp", "dd", "img", "e01", "vmdk", "vhd"},
}
WALK_MAX = 40000
SEARCH_MAX = 800
RECENT_DEFAULT = 60
CHUNK = 256 * 1024
PREVIEW_MAX = 512 * 1024
JSON_MAX = 1024 * 1024
WIN_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}

# Run-time switches. The defaults are what an embedding host gets when it imports this module and
# serves `Handler` itself on a loopback port; main() sets them from the command line.
CONFIG = {
    "auth": False,          # require a signed-in session for every file request
    "strict": False,        # check the Host and Origin headers (on whenever main() starts the server)
    "read_only": False,     # refuse every change
    "places": True,         # allow switching between Home and the drives
    "trash": os.name == "nt",   # delete to the Recycle Bin where there is one
    "tls": False,
    "port": 8095,
    "max_upload": 4 * 1024 ** 3,
    "idle": 12 * 3600,      # a session ends after this long without a request
    "lifetime": 7 * 86400,  # ... and after this long whatever happens
    "hosts": set(),
    "log": False,
}

_marks = {}          # normalised absolute path -> {"path": absolute path, "starred": bool, "tag": str}
_marks_loaded = False
_marks_lock = threading.RLock()
_last_cwd = ""


class ApiError(Exception):
    def __init__(self, status, message, headers=None):
        Exception.__init__(self, message)
        self.status, self.message, self.headers = status, message, headers or {}


def audit(handler, event):
    if CONFIG["log"]:
        ip = handler.client_address[0] if handler is not None else "-"
        sys.stderr.write("%s  %-15s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), ip, event))
        sys.stderr.flush()


# ----------------------------------------------------------------- marks --
def _mkey(full):
    return os.path.normcase(os.path.abspath(full)).replace("\\", "/")


def _load_marks():
    global _marks, _marks_loaded
    with _marks_lock:
        _marks_loaded = True
        try:
            with open(MARKS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            _marks = {}
            return
        if isinstance(raw, dict) and raw.get("version") == 2:
            _marks = {k: v for k, v in (raw.get("marks") or {}).items() if isinstance(v, dict) and v.get("path")}
            return
        # version 1 kept paths relative to whatever the root was; read them as relative to Home
        _marks = {}
        for rel, m in (raw.items() if isinstance(raw, dict) else []):
            full = os.path.abspath(os.path.join(HOME, rel))
            if isinstance(m, dict) and os.path.exists(full):
                _marks[_mkey(full)] = {"path": full, "starred": bool(m.get("starred")), "tag": m.get("tag", "")}


def _ensure_marks():
    if not _marks_loaded:
        _load_marks()


def _save_marks():
    try:
        tmp = MARKS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "marks": _marks}, f)
        os.replace(tmp, MARKS_FILE)
    except Exception:
        pass


def _mark_of(full):
    _ensure_marks()
    return _marks.get(_mkey(full), {})


def set_mark(rel, starred=None, tag=None):
    full = _safe(rel)
    if not os.path.exists(full):
        raise FileNotFoundError(rel)
    with _marks_lock:
        _ensure_marks()
        key = _mkey(full)
        m = dict(_marks.get(key, {"path": full, "starred": False, "tag": ""}))
        if starred is not None:
            m["starred"] = bool(starred)
        if tag is not None:
            if tag and tag not in TAG_VALUES:
                raise ValueError("unknown tag")
            m["tag"] = tag
        if not m["starred"] and not m["tag"]:
            _marks.pop(key, None)
        else:
            _marks[key] = m
        _save_marks()
        return {"starred": m["starred"], "tag": m["tag"]}


def _move_marks(old_full, new_full):
    old, new = _mkey(old_full), _mkey(new_full)
    if old == new:
        return
    with _marks_lock:
        _ensure_marks()
        changed = False
        for key in list(_marks.keys()):
            if key == old or key.startswith(old + "/"):
                m = _marks.pop(key)
                m["path"] = os.path.abspath(new_full) + m["path"][len(os.path.abspath(old_full)):]
                _marks[new + key[len(old):]] = m
                changed = True
        if changed:
            _save_marks()


def _drop_marks(full):
    old = _mkey(full)
    with _marks_lock:
        _ensure_marks()
        hit = [k for k in _marks if k == old or k.startswith(old + "/")]
        for k in hit:
            _marks.pop(k, None)
        if hit:
            _save_marks()


def _marks_in_root():
    _ensure_marks()
    root = _mkey(ROOT).rstrip("/")
    with _marks_lock:
        return [(k, dict(m)) for k, m in _marks.items() if k == root or k.startswith(root + "/")]


def tag_counts():
    counts = {v: 0 for v in TAG_VALUES}
    starred = 0
    for _, m in _marks_in_root():
        if m.get("tag") in counts:
            counts[m["tag"]] += 1
        if m.get("starred"):
            starred += 1
    return {"counts": counts, "starred": starred}


# --------------------------------------------------------------- helpers --
def list_drives():
    out = []
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            root = letter + ":" + os.sep
            if os.path.exists(root):
                out.append(root)
    else:
        out = ["/"]
    return out


def _inside(path, root):
    path, root = os.path.normcase(path), os.path.normcase(root)
    base = root if root.endswith(os.sep) else root + os.sep     # drive roots (C:\) already end in a separator
    return path == root or path.startswith(base)


def _safe(rel):
    """Turn a path sent by the page into an absolute one, or refuse it.

    The path is taken relative to ROOT. Both the plain path and the path with every link
    resolved must stay inside ROOT, so neither `..` nor a symlink or junction leads out."""
    if not isinstance(rel, str) or "\x00" in rel:
        raise ValueError("invalid path")
    rel = rel.replace("\\", "/").strip().lstrip("/")
    full = os.path.abspath(os.path.join(ROOT, rel))
    if not _inside(full, ROOT):
        raise ValueError("path is outside the root")
    try:
        if not _inside(os.path.realpath(full), os.path.realpath(ROOT)):
            raise ValueError("path is outside the root")
    except OSError:
        raise ValueError("invalid path")
    return full


def _rel(full):
    r = os.path.relpath(full, ROOT)
    return "" if r == "." else r.replace("\\", "/")


def _iso(ts):
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _ext(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name.strip(".") else ""


def category_of(name, is_dir):
    if is_dir:
        return None
    ext = _ext(name)
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "file"


def entry_of(full, st=None, is_dir=None):
    st = st or os.stat(full)
    is_dir = os.path.isdir(full) if is_dir is None else is_dir
    name = os.path.basename(full)
    mark = _mark_of(full)
    return {
        "name": name,
        "is_dir": is_dir,
        "size": None if is_dir else st.st_size,
        "modified": _iso(st.st_mtime),
        "created": _iso(getattr(st, "st_birthtime", st.st_ctime)),
        "rel_path": _rel(full),
        "category": category_of(name, is_dir),
        "ext": "" if is_dir else _ext(name),
        "parent": _rel(os.path.dirname(full)),
        "starred": bool(mark.get("starred")),
        "tag": mark.get("tag", ""),
    }


def root_name():
    return os.path.basename(ROOT.rstrip("\\/")) or ROOT.replace("\\", "/").rstrip("/") or "/"


def list_dir(rel):
    global _last_cwd
    full = _safe(rel)
    if not os.path.exists(full):
        raise FileNotFoundError(rel)
    if not os.path.isdir(full):
        raise NotADirectoryError(rel)
    entries = []
    with os.scandir(full) as it:
        children = sorted(it, key=lambda e: e.name.lower())
    for e in children:
        try:
            entries.append(entry_of(e.path, e.stat(), e.is_dir()))
        except OSError:
            continue
    _last_cwd = _rel(full)
    crumbs, acc = [], ""
    for part in [p for p in _last_cwd.split("/") if p]:
        acc = (acc + "/" + part) if acc else part
        crumbs.append({"name": part, "path": acc})
    try:
        free = shutil.disk_usage(full).free
    except OSError:
        free = None
    return {
        "rootName": root_name(),
        "cwd": _last_cwd,
        "parent": (os.path.dirname(_last_cwd).replace("\\", "/") if _last_cwd else None),
        "crumbs": crumbs,
        "entries": entries,
        "count": len(entries),
        "free": free,
    }


def tree(rel):
    full = _safe(rel)
    if not os.path.isdir(full):
        raise NotADirectoryError(rel)
    dirs = []
    with os.scandir(full) as it:
        children = sorted(it, key=lambda e: e.name.lower())
    for e in children:
        try:
            if not e.is_dir():
                continue
        except OSError:
            continue
        has = False
        try:
            with os.scandir(e.path) as kids:
                for k in kids:
                    try:
                        if k.is_dir():
                            has = True
                            break
                    except OSError:
                        continue
        except OSError:
            has = False
        dirs.append({"name": e.name, "rel_path": _rel(e.path), "has_children": has})
    return {"path": _rel(full), "dirs": dirs}


def _walk(start, max_entries=WALK_MAX):
    queue, seen = [start], 0
    while queue:
        d = queue.pop(0)
        try:
            with os.scandir(d) as it:
                children = sorted(it, key=lambda c: c.name.lower())
        except OSError:
            continue
        for c in children:
            try:
                st = c.stat()
                is_dir = c.is_dir()
                link = c.is_symlink()
            except OSError:
                continue
            seen += 1
            yield c.path, st, is_dir
            if seen >= max_entries:
                return
            if is_dir and not link:
                queue.append(c.path)


def search(q, rel=""):
    q = (q or "").strip().lower()
    if not q:
        return {"entries": [], "truncated": False, "scanned": 0}
    start = _safe(rel)
    if not os.path.isdir(start):
        raise NotADirectoryError(rel)
    hits, scanned, trunc = [], 0, False
    for path, st, is_dir in _walk(start):
        scanned += 1
        if q in os.path.basename(path).lower():
            if len(hits) >= SEARCH_MAX:
                trunc = True
                break
            hits.append(entry_of(path, st, is_dir))
    return {"entries": hits, "truncated": trunc or scanned >= WALK_MAX, "scanned": scanned}


def recent(limit=RECENT_DEFAULT):
    files, seen = [], 0
    for path, st, is_dir in _walk(ROOT):
        seen += 1
        if not is_dir:
            files.append((st.st_mtime, path, st))
    files.sort(key=lambda r: r[0], reverse=True)
    return {"entries": [entry_of(p, s, False) for _, p, s in files[:limit]],
            "truncated": seen >= WALK_MAX, "scanned": seen}


def by_mark(kind, tag=""):
    entries, stale = [], []
    for _, m in _marks_in_root():
        keep = m.get("starred") if kind == "starred" else (m.get("tag") == tag)
        if not keep:
            continue
        full = m["path"]
        try:
            if not os.path.exists(full):
                stale.append(full)
                continue
            _safe(_rel(full))
            entries.append(entry_of(full))
        except (ValueError, OSError):
            continue
    for full in stale:
        _drop_marks(full)
    return {"entries": entries, "truncated": False, "scanned": len(entries)}


def dir_size(rel):
    full = _safe(rel)
    if not os.path.isdir(full):
        raise NotADirectoryError(rel)
    total, files, folders, seen = 0, 0, 0, 0
    for _, st, is_dir in _walk(full):
        seen += 1
        if is_dir:
            folders += 1
        else:
            files += 1
            total += st.st_size
    return {"bytes": total, "files": files, "folders": folders, "truncated": seen >= WALK_MAX}


# ----------------------------------------------------------- mutations ----
def _valid_name(name):
    if not isinstance(name, str):
        raise ValueError("invalid name")
    name = name.strip()
    if (not name or name in (".", "..") or len(name) > 255 or name != name.rstrip(". ")
            or any(c in name for c in '<>:"|?*/\\') or any(ord(c) < 32 for c in name)
            or name.split(".")[0].lower() in WIN_RESERVED):
        raise ValueError("that name is not allowed")
    return name


def unique_name(directory, name):
    if not os.path.exists(os.path.join(directory, name)):
        return name
    stem, dot, suffix = name.rpartition(".")
    base, ext = (stem, "." + suffix) if dot and stem else (name, "")
    for i in range(2, 1000):
        cand = "%s %d%s" % (base, i, ext)
        if not os.path.exists(os.path.join(directory, cand)):
            return cand
    return "%s-%d%s" % (base, int(time.time()), ext)


def save_upload(rel_dir, filename, stream, length):
    """Stream an upload to a temporary file beside its destination, then move it into place."""
    d = _safe(rel_dir)
    if not os.path.isdir(d):
        raise NotADirectoryError(rel_dir)
    name = _valid_name(filename)
    fd, tmp = tempfile.mkstemp(prefix=".filedeck-", suffix=".part", dir=d)
    try:
        left = length
        with os.fdopen(fd, "wb") as f:
            while left > 0:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    raise ApiError(400, "the upload stopped before it finished")
                f.write(chunk)
                left -= len(chunk)
        dest = os.path.join(d, unique_name(d, name))
        os.replace(tmp, dest)
        return dest
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def make_dir(rel_dir, name):
    parent = _safe(rel_dir)
    if not os.path.isdir(parent):
        raise NotADirectoryError(rel_dir)
    new = os.path.join(parent, _valid_name(name))
    if os.path.exists(new):
        raise FileExistsError(new)
    os.mkdir(new)
    return new


def _check_into(src, dest_dir, verb):
    if os.path.isdir(src) and _inside(dest_dir, src):
        raise ValueError("cannot %s a folder into itself" % verb)


def move_path(rel, dest_dir_rel):
    src = _safe(rel)
    if src == ROOT:
        raise PermissionError("the root cannot be moved")
    if not os.path.exists(src):
        raise FileNotFoundError(rel)
    dest_dir = _safe(dest_dir_rel)
    if not os.path.isdir(dest_dir):
        raise NotADirectoryError(dest_dir_rel)
    _check_into(src, dest_dir, "move")
    dest = os.path.join(dest_dir, os.path.basename(src))
    if os.path.normcase(dest) == os.path.normcase(src):
        return src
    if os.path.exists(dest):
        raise FileExistsError(dest)
    shutil.move(src, dest)
    _move_marks(src, dest)
    return dest


def copy_path(rel, dest_dir_rel):
    src = _safe(rel)
    if not os.path.exists(src):
        raise FileNotFoundError(rel)
    dest_dir = _safe(dest_dir_rel)
    if not os.path.isdir(dest_dir):
        raise NotADirectoryError(dest_dir_rel)
    _check_into(src, dest_dir, "copy")
    dest = os.path.join(dest_dir, unique_name(dest_dir, os.path.basename(src)))
    if os.path.isdir(src):
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest)
    return dest


def rename_path(rel, new_name):
    src = _safe(rel)
    if src == ROOT:
        raise PermissionError("the root cannot be renamed")
    if not os.path.exists(src):
        raise FileNotFoundError(rel)
    dest = os.path.join(os.path.dirname(src), _valid_name(new_name))
    if dest == src:
        return src
    if os.path.exists(dest) and os.path.normcase(dest) != os.path.normcase(src):
        raise FileExistsError(dest)
    os.rename(src, dest)
    _move_marks(src, dest)
    return dest


def _to_recycle_bin(full):
    """Windows: send a path to the Recycle Bin. Raises OSError when the shell refuses."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", ctypes.c_void_p)]

    buf = ctypes.create_unicode_buffer(full + "\0")           # the list of paths ends in two NULs
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3                                               # FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400              # allow undo, no confirmation, silent, no error box
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted or os.path.exists(full):
        raise OSError("could not move to the Recycle Bin (code %d)" % rc)


def delete_path(rel):
    full = _safe(rel)
    if full == ROOT:
        raise PermissionError("the root cannot be deleted")
    if not os.path.lexists(full):
        raise FileNotFoundError(rel)
    if CONFIG["trash"]:
        _to_recycle_bin(full)
    elif os.path.isdir(full) and not os.path.islink(full):
        shutil.rmtree(full)
    else:
        os.remove(full)
    _drop_marks(full)


def sha256_of(rel):
    full = _safe(rel)
    if not os.path.isfile(full):
        raise FileNotFoundError(rel)
    h = hashlib.sha256()
    with open(full, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_preview(rel):
    full = _safe(rel)
    if not os.path.isfile(full):
        raise FileNotFoundError(rel)
    ext = _ext(os.path.basename(full))
    if ext not in PREVIEWABLE:
        raise ValueError("no text preview for this kind of file")
    size = os.path.getsize(full)
    with open(full, "rb") as f:
        raw = f.read(PREVIEW_MAX)
    return {"kind": "text", "content": raw.decode("utf-8", "replace"), "truncated": size > PREVIEW_MAX}


def build_zip(rels, out):
    """Write the chosen files and folders into `out` (a seekable file) as one zip."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for rel in rels:
            try:
                full = _safe(rel)
            except ValueError:
                continue
            if not os.path.exists(full):
                continue
            base = os.path.basename(full)
            if os.path.isdir(full):
                wrote = False
                for r, dirs, files in os.walk(full):
                    dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(r, d))]
                    for fn in files:
                        fp = os.path.join(r, fn)
                        arc = (base + "/" + os.path.relpath(fp, full)).replace("\\", "/")
                        try:
                            zf.write(fp, arcname=arc)
                            wrote = True
                        except OSError:
                            continue
                if not wrote:
                    zf.writestr(base + "/", "")
            else:
                try:
                    zf.write(full, arcname=base)
                except OSError:
                    continue


# ------------------------------------------------------------------ auth --
class Password:
    """The one password, kept only as a salted scrypt hash."""
    N, R, P, LEN = 2 ** 15, 8, 1, 32

    def __init__(self):
        self.salt = self.digest = None
        self.lock = threading.Lock()          # one hash at a time: scrypt is deliberately heavy

    def _hash(self, password, salt):
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=self.N, r=self.R, p=self.P,
                              dklen=self.LEN, maxmem=128 * 1024 * 1024)

    def set(self, password):
        self.salt = secrets.token_bytes(16)
        self.digest = self._hash(password, self.salt)

    def verify(self, password):
        if self.digest is None or not isinstance(password, str) or not (0 < len(password) <= 1024):
            return False
        with self.lock:
            return hmac.compare_digest(self._hash(password, self.salt), self.digest)

    def save(self, path):
        data = {"version": 1, "kdf": "scrypt", "n": self.N, "r": self.R, "p": self.P,
                "salt": base64.b64encode(self.salt).decode(), "hash": base64.b64encode(self.digest).decode()}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def load(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if d.get("kdf") != "scrypt" or (d.get("n"), d.get("r"), d.get("p")) != (self.N, self.R, self.P):
                return False
            self.salt, self.digest = base64.b64decode(d["salt"]), base64.b64decode(d["hash"])
            return len(self.digest) == self.LEN
        except Exception:
            return False


class Limiter:
    """Slows password guessing: a per-address lock that doubles, and a brake on the total."""
    FREE, BASE, CAP = 5, 30, 900

    def __init__(self):
        self.by_ip, self.recent, self.lock = {}, [], threading.Lock()

    def wait(self, ip):
        now = time.time()
        with self.lock:
            self.recent = [t for t in self.recent if now - t < 300]
            until = self.by_ip.get(ip, (0, 0))[1]
            if len(self.recent) >= 40:
                until = max(until, self.recent[-1] + 60)
            return max(0, int(until - now + 0.999))

    def fail(self, ip):
        now = time.time()
        with self.lock:
            n = self.by_ip.get(ip, (0, 0))[0] + 1
            until = now + min(self.CAP, self.BASE * 2 ** (n - self.FREE)) if n >= self.FREE else 0
            self.by_ip[ip] = (n, until)
            self.recent.append(now)
            if len(self.by_ip) > 5000:
                self.by_ip.clear()

    def ok(self, ip):
        with self.lock:
            self.by_ip.pop(ip, None)


PASSWORD = Password()
LIMITER = Limiter()
SESSIONS = {}            # sha256(cookie token) -> {"csrf", "created", "seen"}
TICKETS = {}             # one-use download tickets -> {"paths", "expires", "sid"}
_state_lock = threading.Lock()


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def cookie_name():
    return "filedeck_sid_%d" % CONFIG["port"]


def new_session():
    token, now = secrets.token_urlsafe(32), time.time()
    sess = {"csrf": secrets.token_urlsafe(24), "created": now, "seen": now}
    with _state_lock:
        for k in [k for k, s in SESSIONS.items() if now - s["seen"] > CONFIG["idle"] or now - s["created"] > CONFIG["lifetime"]]:
            SESSIONS.pop(k, None)
        while len(SESSIONS) >= 64:
            SESSIONS.pop(min(SESSIONS, key=lambda k: SESSIONS[k]["seen"]), None)
        SESSIONS[_digest(token)] = sess
    return token, sess


def find_session(token):
    if not token:
        return None, None
    key, now = _digest(token), time.time()
    with _state_lock:
        s = SESSIONS.get(key)
        if not s:
            return None, None
        if now - s["seen"] > CONFIG["idle"] or now - s["created"] > CONFIG["lifetime"]:
            SESSIONS.pop(key, None)
            return None, None
        s["seen"] = now
        return key, s


# ------------------------------------------------------------- handler ---
def _range(header, size):
    if not header or not header.startswith("bytes=") or "," in header:
        return None, None
    first, _, last = header[6:].strip().partition("-")
    try:
        if not first:
            length = int(last)
            if length <= 0:
                return None, None
            start, end = max(0, size - length), size - 1
        else:
            start = int(first)
            end = int(last) if last else size - 1
    except ValueError:
        return None, None
    if start >= size or end < start:
        return None, None
    return start, min(end, size - 1)


def _disposition(kind, name):
    fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name) or "file"
    return "%s; filename=\"%s\"; filename*=UTF-8''%s" % (kind, fallback, quote(name, safe=""))


PAGE_CSP = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; img-src 'self' data: blob:; "
            "media-src 'self'; connect-src 'self'; frame-src 'self'; manifest-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
FILE_CSP = "default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; sandbox"
GET_PUBLIC = {"/", "/index.html", "/api/session"}
POST_PUBLIC = {"/api/login", "/api/logout"}
POST_READS = {"/api/login", "/api/logout", "/api/zip", "/api/setroot"}      # allowed in read-only mode


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FileDeck"
    sys_version = ""
    timeout = 120

    # ---- responses
    def _headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if CONFIG["tls"]:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _send(self, body, ctype="text/plain; charset=utf-8", status=200, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self._headers(status, ctype, len(body), extra)
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True

    def _json(self, obj, status=200, extra=None):
        self._send(json.dumps(obj), "application/json; charset=utf-8", status, extra)

    def _err(self, msg, status=400, extra=None):
        self._json({"error": msg}, status, extra)

    def _copy(self, f, length):
        if self.command == "HEAD":
            return
        try:
            while length > 0:
                chunk = f.read(min(CHUNK, length))
                if not chunk:
                    break
                self.wfile.write(chunk)
                length -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True

    def _serve_file(self, full, attach=False):
        if not os.path.isfile(full):
            raise FileNotFoundError(full)
        name = os.path.basename(full)
        ext = _ext(name)
        size = os.path.getsize(full)
        extra = {"Accept-Ranges": "bytes", "Content-Security-Policy": FILE_CSP,
                 "Last-Modified": self.date_time_string(os.path.getmtime(full))}
        if attach:
            ctype, kind = "application/octet-stream", "attachment"
        elif ext in INLINE_TYPES:
            ctype, kind = INLINE_TYPES[ext], "inline"
            if ext == "pdf":                       # the browser's PDF viewer does not run inside a sandbox
                extra["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'self'"
        elif ext == "svg":
            ctype, kind = "image/svg+xml", "inline"       # sandboxed by FILE_CSP: it draws, its scripts do not run
        elif ext in PREVIEWABLE or (mimetypes.guess_type(name)[0] or "").startswith("text/"):
            ctype, kind = "text/plain; charset=utf-8", "inline"
        else:
            ctype, kind = "application/octet-stream", "attachment"
        extra["Content-Disposition"] = _disposition(kind, name)
        start, end = _range(self.headers.get("Range", ""), size)
        with open(full, "rb") as f:
            if start is not None:
                extra["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
                self._headers(206, ctype, end - start + 1, extra)
                f.seek(start)
                self._copy(f, end - start + 1)
            else:
                self._headers(200, ctype, size, extra)
                self._copy(f, size)

    # ---- request checks
    def _session(self):
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
            token = jar[cookie_name()].value if cookie_name() in jar else ""
        except Exception:
            token = ""
        return find_session(token)

    def _host_ok(self):
        if not CONFIG["strict"]:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0] if ":" in host else host
        if name in CONFIG["hosts"]:
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def _origin_ok(self):
        if not CONFIG["strict"]:
            return True
        origin = self.headers.get("Origin")
        if not origin:
            return True                       # not a browser; the header and token checks still apply
        return urlparse(origin).netloc.lower() == (self.headers.get("Host") or "").strip().lower()

    def _set_cookie(self, token, max_age):
        parts = ["%s=%s" % (cookie_name(), token), "Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=%d" % max_age]
        if CONFIG["tls"]:
            parts.append("Secure")
        return "; ".join(parts)

    def _info(self, sess):
        open_ = not CONFIG["auth"] or sess is not None
        info = {"auth": CONFIG["auth"], "authed": open_, "version": VERSION}
        if open_:
            info.update({"csrf": sess["csrf"] if sess else "", "readOnly": CONFIG["read_only"],
                         "places": CONFIG["places"], "trash": CONFIG["trash"], "rootName": root_name(),
                         "maxUpload": CONFIG["max_upload"], "previewable": sorted(PREVIEWABLE),
                         "inline": sorted(INLINE_TYPES)})
        return info

    # ---- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self._get()
        except ApiError as e:
            self._err(e.message, e.status, e.headers)
        except (FileNotFoundError, NotADirectoryError):
            self._err("not found", 404)
        except PermissionError:
            self._err("access denied", 403)
        except ValueError as e:
            self._err(str(e), 400)
        except OSError as e:
            self._err(e.strerror or "the system refused that", 500)
        except Exception:
            self._err("something went wrong on the server", 500)

    def _get(self):
        if not self._host_ok():
            return self._send("This address is not allowed for this server.", status=403)
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        g = lambda k, d="": (q.get(k, [d])[0])
        if path in ("/", "/index.html"):
            nonce = secrets.token_urlsafe(18)
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                page = f.read().replace(b"<script>", b'<script nonce="' + nonce.encode() + b'">')
            return self._send(page, "text/html; charset=utf-8", extra={"Content-Security-Policy": PAGE_CSP % nonce})
        if path.lstrip("/") in STATIC:
            with open(os.path.join(HERE, path.lstrip("/")), "rb") as f:
                return self._send(f.read(), STATIC[path.lstrip("/")], extra={"Cache-Control": "max-age=3600"})
        _, sess = self._session()
        if path == "/api/session":
            return self._json(self._info(sess))
        if CONFIG["auth"] and sess is None:
            if path.startswith("/api/"):
                return self._err("sign in to continue", 401)
            return self._send("Sign in to FileDeck first.", status=401)
        if path == "/api/list":
            return self._json(list_dir(g("path")))
        if path == "/api/roots":
            if not CONFIG["places"]:
                return self._json({"current": "", "home": "", "drives": []})
            return self._json({"current": ROOT, "home": HOME, "drives": list_drives()})
        if path == "/api/cwd":
            return self._json({"cwd": _last_cwd})
        if path == "/api/tree":
            return self._json(tree(g("path")))
        if path == "/api/search":
            return self._json(search(g("q"), g("path")))
        if path == "/api/dirsize":
            return self._json(dir_size(g("path")))
        if path == "/api/hash":
            return self._json({"sha256": sha256_of(g("path"))})
        if path == "/api/preview":
            return self._json(read_preview(g("path")))
        if path == "/api/marks":
            return self._json(tag_counts())
        if path == "/api/smart":
            kind = g("kind")
            if kind == "recent":
                try:
                    lim = max(1, min(int(g("limit", RECENT_DEFAULT)), 500))
                except ValueError:
                    lim = RECENT_DEFAULT
                return self._json(recent(lim))
            if kind == "starred":
                return self._json(by_mark("starred"))
            if kind == "tag" and g("tag") in TAG_VALUES:
                return self._json(by_mark("tag", g("tag")))
            return self._err("unknown list")
        if path in ("/api/inline", "/raw"):
            return self._serve_file(_safe(g("path")))
        if path == "/api/download":
            return self._serve_file(_safe(g("path")), attach=True)
        if path == "/api/zip":
            return self._send_zip(g("ticket"))
        return self._send("Not found", status=404)

    def _send_zip(self, ticket):
        sid, _ = self._session()
        with _state_lock:
            t = TICKETS.pop(ticket, None)
        if not t or t["expires"] < time.time() or t["sid"] != sid:
            raise ApiError(404, "that download link has expired")
        with tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024) as tmp:
            build_zip(t["paths"], tmp)
            size = tmp.tell()
            tmp.seek(0)
            self._headers(200, "application/zip", size, {"Content-Disposition": _disposition("attachment", t["name"])})
            self._copy(tmp, size)

    # ---- POST
    def _length(self):
        try:
            return max(0, int(self.headers.get("Content-Length", "0") or 0))
        except ValueError:
            raise ApiError(400, "bad Content-Length")

    def _read_json(self):
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            raise ApiError(415, "send JSON")
        n = self._length()
        if n > JSON_MAX:
            raise ApiError(413, "request too large")
        raw = self.rfile.read(n) if n else b""
        self._unread = False
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid JSON")
        if not isinstance(d, dict):
            raise ApiError(400, "invalid JSON")
        return d

    def do_POST(self):
        self._unread = True
        try:
            self._post()
        except ApiError as e:
            self._fail(e.message, e.status, e.headers)
        except FileExistsError:
            self._fail("something with that name is already there", 409)
        except (FileNotFoundError, NotADirectoryError):
            self._fail("not found", 404)
        except PermissionError as e:
            self._fail(str(e) if e.errno is None and str(e) else "access denied", 403)
        except ValueError as e:
            self._fail(str(e), 400)
        except OSError as e:
            self._fail(e.strerror or str(e) or "the system refused that", 507 if e.errno == 28 else 500)
        except Exception:
            self._fail("something went wrong on the server", 500)

    def _fail(self, msg, status, extra=None):
        if self._unread:
            self.close_connection = True          # the body was never read; do not reuse the connection
        self._err(msg, status, extra)

    def _post(self):
        if not self._host_ok():
            raise ApiError(403, "this address is not allowed for this server")
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        # A page on another site cannot set this header without the browser asking first, and this
        # server never grants that, so a cross-site form or script cannot reach anything below.
        if self.headers.get("X-FileDeck") != "1" or not self._origin_ok():
            raise ApiError(403, "request refused")
        sid, sess = self._session()
        if path == "/api/login":
            return self._login(self._read_json())
        if path == "/api/logout":
            self._read_json()
            if sid:
                with _state_lock:
                    SESSIONS.pop(sid, None)
                audit(self, "sign-out")
            return self._json({"ok": True}, extra={"Set-Cookie": self._set_cookie("", 0)})
        if CONFIG["auth"]:
            if sess is None:
                raise ApiError(401, "sign in to continue")
            if not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), sess["csrf"]):
                raise ApiError(403, "request refused")
        if CONFIG["read_only"] and path not in POST_READS:
            raise ApiError(403, "this server is read-only")
        if path == "/api/upload":
            return self._upload(q)
        d = self._read_json()
        s = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        paths = [p for p in (d.get("paths") if isinstance(d.get("paths"), list) else []) if isinstance(p, str) and p][:2000]
        if path == "/api/setroot":
            return self._setroot(s("root"))
        if path == "/api/zip":
            if not paths:
                raise ApiError(400, "nothing selected")
            for p in paths:
                _safe(p)
            name = (os.path.basename(paths[0].rstrip("/")) if len(paths) == 1 else "FileDeck selection") + ".zip"
            ticket = secrets.token_urlsafe(24)
            with _state_lock:
                now = time.time()
                for k in [k for k, t in TICKETS.items() if t["expires"] < now]:
                    TICKETS.pop(k, None)
                TICKETS[ticket] = {"paths": paths, "expires": now + 120, "sid": sid, "name": name}
            return self._json({"ok": True, "ticket": ticket})
        if path == "/api/mkdir":
            new = make_dir(s("path"), s("name"))
            audit(self, "mkdir %s" % _rel(new))
            return self._json({"ok": True, "rel_path": _rel(new)})
        if path == "/api/rename":
            if not s("path"):
                raise ApiError(400, "missing path")
            new = rename_path(s("path"), s("name"))
            audit(self, "rename %s -> %s" % (s("path"), _rel(new)))
            return self._json({"ok": True, "rel_path": _rel(new)})
        if path in ("/api/move", "/api/copy", "/api/delete"):
            if not paths:
                raise ApiError(400, "nothing selected")
            op = path.rsplit("/", 1)[1]
            done, errors = [], []
            for r in paths:
                try:
                    if op == "delete":
                        delete_path(r)
                        done.append(r)
                    else:
                        done.append(_rel((move_path if op == "move" else copy_path)(r, s("dest_dir"))))
                except FileExistsError:
                    errors.append({"path": r, "error": "something with that name is already there"})
                except (FileNotFoundError, NotADirectoryError):
                    errors.append({"path": r, "error": "not found"})
                except (ValueError, PermissionError) as e:
                    errors.append({"path": r, "error": str(e) if not getattr(e, "errno", None) else "access denied"})
                except OSError as e:
                    errors.append({"path": r, "error": e.strerror or str(e) or "the system refused that"})
            audit(self, "%s %d item(s)%s" % (op, len(done), ", %d failed" % len(errors) if errors else ""))
            return self._json({"ok": not errors, "done": done, "errors": errors})
        if path == "/api/mark":
            if not s("path"):
                raise ApiError(400, "missing path")
            starred = d.get("starred")
            tag = d.get("tag")
            state = set_mark(s("path"), starred=starred if isinstance(starred, bool) else None,
                             tag=tag if isinstance(tag, str) else None)
            return self._json({"ok": True, **state})
        raise ApiError(404, "unknown endpoint")

    def _login(self, d):
        if not CONFIG["auth"]:
            return self._json(self._info(None))
        ip = self.client_address[0]
        wait = LIMITER.wait(ip)
        if wait:
            raise ApiError(429, "Too many attempts. Try again in %d seconds." % wait, {"Retry-After": str(wait)})
        if not PASSWORD.verify(d.get("password")):
            LIMITER.fail(ip)
            audit(self, "sign-in FAILED")
            raise ApiError(401, "Wrong password.")
        LIMITER.ok(ip)
        token, sess = new_session()
        audit(self, "sign-in")
        return self._json(self._info(sess), extra={"Set-Cookie": self._set_cookie(token, CONFIG["lifetime"])})

    def _setroot(self, root):
        global ROOT
        if not CONFIG["places"]:
            raise ApiError(403, "this server is confined to one folder")
        target = os.path.abspath(root)
        allowed = [HOME] + list_drives()
        if not any(os.path.normcase(target) == os.path.normcase(os.path.abspath(a)) for a in allowed) or not os.path.isdir(target):
            raise ApiError(400, "not one of the listed places")
        ROOT = target
        return self._json({"ok": True, "rootName": root_name()})

    def _upload(self, q):
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked" or self.headers.get("Content-Length") is None:
            raise ApiError(411, "the upload needs a length")
        n = self._length()
        if CONFIG["max_upload"] and n > CONFIG["max_upload"]:
            raise ApiError(413, "that file is larger than this server accepts")
        rel = q.get("path", [""])[0]
        name = q.get("name", [""])[0]
        d = _safe(rel)
        if not os.path.isdir(d):
            raise NotADirectoryError(rel)
        _valid_name(name)
        dest = save_upload(rel, name, self.rfile, n)
        self._unread = False
        audit(self, "upload %s (%d bytes)" % (_rel(dest), n))
        return self._json({"ok": True, "rel_path": _rel(dest), "name": os.path.basename(dest)})

    def log_message(self, *a):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"      # on Windows this option would let another program share the port
    request_queue_size = 64


# ---------------------------------------------------------------- start ---
def _is_loopback(host):
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ask_password():
    while True:
        a = getpass.getpass("New FileDeck password (12 characters or more): ")
        if len(a) < 12:
            print("  Too short.")
            continue
        if a != getpass.getpass("Again: "):
            print("  The two did not match.")
            continue
        return a


def main():
    global ROOT
    ap = argparse.ArgumentParser(description="FileDeck - a file manager for this machine, in the browser.")
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1: this machine only)")
    ap.add_argument("--port", type=int, default=8095)
    ap.add_argument("--root", help="confine browsing to this folder (default: your home folder, with Home and the drives as places)")
    ap.add_argument("--auth", action="store_true", help="require a password even on this machine")
    ap.add_argument("--no-auth", action="store_true", help="no password, even when listening on the network")
    ap.add_argument("--set-password", action="store_true", help="store a password (as a hash) for later runs, then exit")
    ap.add_argument("--clear-password", action="store_true", help="delete the stored password, then exit")
    ap.add_argument("--read-only", action="store_true", help="browse and download only")
    ap.add_argument("--places", dest="places", action="store_true", default=None, help="allow switching to Home and the drives")
    ap.add_argument("--no-places", dest="places", action="store_false", help="stay inside the root")
    ap.add_argument("--permanent-delete", action="store_true", help="delete for good instead of using the Recycle Bin")
    ap.add_argument("--max-upload-mb", type=int, default=4096, help="largest upload accepted, 0 for no limit (default 4096)")
    ap.add_argument("--session-hours", type=float, default=12, help="sign out after this long without activity (default 12)")
    ap.add_argument("--cert", help="TLS certificate (PEM); with --key, serves https")
    ap.add_argument("--key", help="TLS private key (PEM)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME", help="extra host name this server may be reached by")
    ap.add_argument("--quiet", action="store_true", help="do not print sign-ins and changes")
    args = ap.parse_args()

    if args.clear_password:
        if os.path.exists(AUTH_FILE):
            os.remove(AUTH_FILE)
        print("Stored password removed.")
        return 0
    if args.set_password:
        PASSWORD.set(_ask_password())
        PASSWORD.save(AUTH_FILE)
        print("Password stored (hashed) in %s" % os.path.basename(AUTH_FILE))
        return 0
    if args.auth and args.no_auth:
        ap.error("--auth and --no-auth cannot be used together")
    if bool(args.cert) != bool(args.key):
        ap.error("--cert and --key go together")

    ROOT = os.path.abspath(os.path.expanduser(args.root)) if args.root else HOME
    if not os.path.isdir(ROOT):
        ap.error("the root is not a folder: %s" % ROOT)
    local = _is_loopback(args.host)
    names = {"localhost", socket.gethostname().lower(), socket.getfqdn().lower(), socket.gethostname().lower() + ".local"}
    CONFIG.update({
        "auth": args.auth or (not local and not args.no_auth),
        "strict": True,
        "read_only": args.read_only,
        "places": (args.root is None) if args.places is None else args.places,
        "trash": os.name == "nt" and not args.permanent_delete,
        "tls": bool(args.cert),
        "port": args.port,
        "max_upload": max(0, args.max_upload_mb) * 1024 * 1024,
        "idle": max(0.1, args.session_hours) * 3600,
        "hosts": names | {h.lower() for h in args.allow_host},
        "log": not args.quiet,
    })

    generated = None
    if CONFIG["auth"]:
        env = os.environ.get("FILEDECK_PASSWORD")
        if env:
            PASSWORD.set(env)
            source = "from the FILEDECK_PASSWORD environment variable"
        elif PASSWORD.load(AUTH_FILE):
            source = "the one stored with --set-password"
        else:
            generated = "-".join(secrets.token_hex(2) for _ in range(4))
            PASSWORD.set(generated)
            source = "generated for this run"

    try:
        httpd = Server((args.host, args.port), Handler)
    except OSError as e:
        if getattr(e, "winerror", None) == 10048 or e.errno in (48, 98):
            print("Port %d is already in use. Close the other program, or choose another port: --port %d" % (args.port, args.port + 105))
        else:
            print("Cannot listen on %s:%d: %s" % (args.host, args.port, e.strerror or e))
        return 1
    if CONFIG["tls"]:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.cert, args.key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
    _load_marks()

    scheme = "https" if CONFIG["tls"] else "http"
    shown = args.host if args.host not in ("0.0.0.0", "::") else "<this-machine's-address>"
    print("FileDeck %s -> %s://%s:%d/" % (VERSION, scheme, shown, args.port))
    print("  root      %s%s" % (ROOT, "   (Home and the drives can be opened too)" if CONFIG["places"] else "   (confined)"))
    print("  changes   %s" % ("off: read-only" if CONFIG["read_only"] else
                              "on; deletes go to the Recycle Bin" if CONFIG["trash"] else "on; deletes are permanent"))
    if CONFIG["auth"]:
        print("  sign-in   required; password: %s" % source)
        if generated:
            print("            %s" % generated)
            print("            (run with --set-password to choose your own)")
    else:
        print("  sign-in   off")
    if not local and not CONFIG["auth"]:
        print("  WARNING   anyone who can reach this port can read and change these files.")
    if not local and not CONFIG["tls"]:
        print("  NOTE      no TLS: use this on a network you trust, or add --cert/--key, a VPN or an https proxy.")
    print("Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

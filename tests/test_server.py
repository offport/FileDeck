"""End-to-end tests for server.py. Each class starts its own server on a scratch folder.

    python -m unittest discover -s tests -v
"""
import hashlib
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from urllib.parse import quote, urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "server.py")
PASSWORD = "correct horse battery staple"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Deck:
    """A running server plus a tiny client that keeps the cookie and the CSRF token."""

    def __init__(self, *flags, password=None, root=True):
        self.tmp = tempfile.mkdtemp(prefix="filedeck-test-")
        self.root = os.path.join(self.tmp, "root")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.root)
        os.makedirs(self.data)
        self.port = free_port()
        env = dict(os.environ, FILEDECK_DATA=self.data)
        env.pop("FILEDECK_PASSWORD", None)
        if password:
            env["FILEDECK_PASSWORD"] = password
        cmd = [sys.executable, SERVER, "--port", str(self.port), "--quiet", "--permanent-delete"] + list(flags)
        if root:
            cmd += ["--root", self.root]
        self.proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.cookie, self.csrf = "", ""
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("server did not start")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc.stdout.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data=b"hello"):
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return full

    def request(self, method, path, body=None, headers=None, raw=False):
        h = dict(headers or {})
        if self.cookie and "Cookie" not in h:
            h["Cookie"] = self.cookie
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        if raw:
            return r, data
        try:
            return r, json.loads(data.decode("utf-8"))
        except ValueError:
            return r, data

    def get(self, url, **q):
        return self.request("GET", url + ("?" + urlencode(q) if q else ""))

    def post(self, url, obj=None, headers=None, **kw):
        h = {"X-FileDeck": "1", "Content-Type": "application/json"}
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        h.update(headers or {})
        return self.request("POST", url, body=json.dumps(obj or {}).encode(), headers=h, **kw)

    def upload(self, rel_dir, name, data, headers=None):
        h = {"X-FileDeck": "1", "Content-Type": "application/octet-stream"}
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        h.update(headers or {})
        return self.request("POST", "/api/upload?" + urlencode({"path": rel_dir, "name": name}), body=data, headers=h)

    def login(self, password=PASSWORD):
        r, d = self.post("/api/login", {"password": password})
        if r.status == 200:
            self.cookie = r.getheader("Set-Cookie").split(";")[0]
            self.csrf = d["csrf"]
        return r, d


class OpenServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Deck()
        cls.d.write("docs/readme.txt", b"alpha beta")
        cls.d.write("docs/page.html", b"<script>alert(1)</script>")
        cls.d.write("docs/drawing.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
        cls.d.write("docs/data.bin", bytes(range(256)) * 40)
        cls.d.write("pics/photo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        cls.outside = os.path.abspath(cls.d.write("../outside/secret.txt", b"top secret"))

    @classmethod
    def tearDownClass(cls):
        cls.d.stop()

    # ---- the page and what is public
    def test_page_has_a_nonce_and_a_strict_policy(self):
        r, body = self.d.request("GET", "/", raw=True)
        self.assertEqual(r.status, 200)
        csp = r.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'self'", csp)
        nonce = csp.split("'nonce-")[1].split("'")[0]
        self.assertIn(('<script nonce="%s">' % nonce).encode(), body)
        self.assertNotIn(b"<script>", body)
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.getheader("X-Frame-Options"), "SAMEORIGIN")
        r2, _ = self.d.request("GET", "/", raw=True)
        self.assertNotEqual(csp, r2.getheader("Content-Security-Policy"))

    def test_only_listed_static_files_are_served(self):
        self.assertEqual(self.d.request("GET", "/manifest.webmanifest", raw=True)[0].status, 200)
        for p in ("/server.py", "/filedeck-auth.json", "/filedeck-marks.json", "/.gitignore", "/..%2fserver.py", "/tests/test_server.py"):
            self.assertEqual(self.d.request("GET", p, raw=True)[0].status, 404, p)

    def test_session_reports_no_sign_in(self):
        r, d = self.d.get("/api/session")
        self.assertEqual((d["auth"], d["authed"], d["places"], d["readOnly"]), (False, True, False, False))

    # ---- reading
    def test_list_search_tree_hash_preview(self):
        r, d = self.d.get("/api/list", path="")
        self.assertEqual([e["name"] for e in d["entries"]], ["docs", "pics"])
        r, d = self.d.get("/api/list", path="docs")
        self.assertEqual(d["crumbs"], [{"name": "docs", "path": "docs"}])
        r, d = self.d.get("/api/search", q="READ", path="")
        self.assertEqual([e["rel_path"] for e in d["entries"]], ["docs/readme.txt"])
        r, d = self.d.get("/api/tree", path="")
        self.assertEqual([x["name"] for x in d["dirs"]], ["docs", "pics"])
        r, d = self.d.get("/api/hash", path="docs/readme.txt")
        self.assertEqual(d["sha256"], hashlib.sha256(b"alpha beta").hexdigest())
        r, d = self.d.get("/api/preview", path="docs/readme.txt")
        self.assertEqual(d["content"], "alpha beta")
        self.assertEqual(self.d.get("/api/preview", path="docs/data.bin")[0].status, 400)
        self.assertEqual(self.d.get("/api/list", path="nope")[0].status, 404)

    def test_paths_cannot_leave_the_root(self):
        for p in ("..", "../outside", "docs/../../outside", "..\\outside", self.outside, "/" + self.outside,
                  self.outside.replace("\\", "/"), "docs/\x00"):
            for ep in ("/api/list", "/api/preview", "/raw", "/api/download", "/api/hash", "/api/tree", "/api/dirsize"):
                r, d = self.d.get(ep, path=p)
                self.assertIn(r.status, (400, 404), "%s %r -> %s" % (ep, p, r.status))
                self.assertNotIn(b"top secret", json.dumps(d).encode() if not isinstance(d, bytes) else d)
        self.assertEqual(self.d.post("/api/delete", {"paths": ["../outside/secret.txt"]})[1]["ok"], False)
        self.assertEqual(self.d.post("/api/copy", {"paths": ["docs/readme.txt"], "dest_dir": "../outside"})[1]["ok"], False)
        self.assertEqual(self.d.upload("../outside", "x.txt", b"x")[0].status, 400)
        self.assertTrue(os.path.exists(self.outside))

    def test_links_cannot_leave_the_root(self):
        link = os.path.join(self.d.root, "way-out")
        target = os.path.dirname(self.outside)
        try:
            if os.name == "nt":
                subprocess.check_call(["cmd", "/c", "mklink", "/J", link, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.symlink(target, link)
        except Exception as e:
            self.skipTest("cannot make a link here: %s" % e)
        try:
            self.assertEqual(self.d.get("/api/list", path="way-out")[0].status, 400)
            self.assertEqual(self.d.get("/raw", path="way-out/secret.txt")[0].status, 400)
            self.assertEqual(self.d.upload("way-out", "x.txt", b"x")[0].status, 400)
        finally:
            if os.name == "nt":
                os.rmdir(link)
            else:
                os.remove(link)

    def test_files_from_the_folder_never_run_as_pages(self):
        r, body = self.d.request("GET", "/raw?path=docs/page.html", raw=True)
        self.assertEqual(r.getheader("Content-Type"), "text/plain; charset=utf-8")
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))
        r, _ = self.d.request("GET", "/raw?path=docs/drawing.svg", raw=True)
        self.assertEqual(r.getheader("Content-Type"), "image/svg+xml")
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        r, _ = self.d.request("GET", "/raw?path=docs/data.bin", raw=True)
        self.assertTrue(r.getheader("Content-Disposition").startswith("attachment"))
        r, _ = self.d.request("GET", "/raw?path=pics/photo.png", raw=True)
        self.assertEqual(r.getheader("Content-Type"), "image/png")
        self.assertTrue(r.getheader("Content-Disposition").startswith("inline"))

    def test_download_and_ranges(self):
        want = bytes(range(256)) * 40
        r, body = self.d.request("GET", "/api/download?path=docs/data.bin", raw=True)
        self.assertEqual(body, want)
        self.assertTrue(r.getheader("Content-Disposition").startswith("attachment"))
        r, body = self.d.request("GET", "/raw?path=pics/photo.png", headers={"Range": "bytes=0-7"}, raw=True)
        self.assertEqual((r.status, body, r.getheader("Content-Range")), (206, b"\x89PNG\r\n\x1a\n", "bytes 0-7/72"))
        r, body = self.d.request("GET", "/api/download?path=docs/data.bin", headers={"Range": "bytes=-16"}, raw=True)
        self.assertEqual((r.status, body), (206, want[-16:]))
        r, body = self.d.request("HEAD", "/api/download?path=docs/data.bin", raw=True)
        self.assertEqual((r.status, body, r.getheader("Content-Length")), (200, b"", str(len(want))))

    # ---- request forgery and rebinding
    def test_posts_need_the_header_and_a_matching_origin(self):
        body = json.dumps({"path": "", "name": "forged"}).encode()
        r, _ = self.d.request("POST", "/api/mkdir", body=body, headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 403)
        r, _ = self.d.request("POST", "/api/mkdir", body=b"path=&name=forged", headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 403)
        r, _ = self.d.post("/api/mkdir", {"path": "", "name": "forged"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        r, _ = self.d.request("POST", "/api/mkdir", body=b"path=&name=forged", headers={"X-FileDeck": "1", "Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)
        self.assertFalse(os.path.exists(os.path.join(self.d.root, "forged")))
        r, _ = self.d.post("/api/mkdir", {"path": "", "name": "same-origin"}, headers={"Origin": "http://127.0.0.1:%d" % self.d.port})
        self.assertEqual(r.status, 200)
        os.rmdir(os.path.join(self.d.root, "same-origin"))

    def test_unknown_host_names_are_refused(self):
        r, _ = self.d.request("GET", "/api/list?path=", headers={"Host": "evil.example:%d" % self.d.port})
        self.assertEqual(r.status, 403)
        r, _ = self.d.request("GET", "/", headers={"Host": "evil.example"}, raw=True)
        self.assertEqual(r.status, 403)
        r, _ = self.d.request("GET", "/api/list?path=", headers={"Host": "localhost:%d" % self.d.port})
        self.assertEqual(r.status, 200)

    # ---- changes
    def test_folder_rename_copy_move_delete(self):
        d = self.d
        self.assertEqual(d.post("/api/mkdir", {"path": "", "name": "work"})[0].status, 200)
        self.assertEqual(d.post("/api/mkdir", {"path": "", "name": "work"})[0].status, 409)
        d.write("work/a.txt", b"A")
        self.assertEqual(d.post("/api/rename", {"path": "work/a.txt", "name": "b.txt"})[1]["rel_path"], "work/b.txt")
        r, x = d.post("/api/copy", {"paths": ["work/b.txt"], "dest_dir": "work"})
        self.assertEqual(x["done"], ["work/b 2.txt"])
        self.assertEqual(d.post("/api/mkdir", {"path": "work", "name": "inner"})[0].status, 200)
        r, x = d.post("/api/move", {"paths": ["work/b.txt", "work/missing.txt"], "dest_dir": "work/inner"})
        self.assertEqual((x["ok"], x["done"], x["errors"][0]["error"]), (False, ["work/inner/b.txt"], "not found"))
        r, x = d.post("/api/move", {"paths": ["work"], "dest_dir": "work/inner"})
        self.assertIn("into itself", x["errors"][0]["error"])
        r, x = d.post("/api/delete", {"paths": ["work"]})
        self.assertTrue(x["ok"])
        self.assertFalse(os.path.exists(os.path.join(d.root, "work")))
        self.assertEqual(d.post("/api/delete", {"paths": ["."]})[1]["ok"], False)
        self.assertTrue(os.path.isdir(d.root))

    def test_bad_names_are_refused(self):
        for name in ("", ".", "..", "a/b", "a\\b", "con", "NUL.txt", "x.", "a:b", "q?", "tab\tname", "n" * 300):
            self.assertEqual(self.d.post("/api/mkdir", {"path": "", "name": name})[0].status, 400, repr(name))
            self.assertEqual(self.d.upload("", name, b"x")[0].status, 400, repr(name))
        self.assertEqual(sorted(os.listdir(self.d.root)), ["docs", "pics"])

    def test_upload(self):
        d = self.d
        payload = os.urandom(300000)
        r, x = d.upload("pics", "ünï cödé 文件.bin", payload)
        self.assertEqual((r.status, x["name"]), (200, "ünï cödé 文件.bin"))
        r, x2 = d.upload("pics", "ünï cödé 文件.bin", b"second")
        self.assertEqual(x2["name"], "ünï cödé 文件 2.bin")
        r, body = d.request("GET", "/api/download?path=" + quote(x["rel_path"]), raw=True)
        self.assertEqual(body, payload)
        self.assertIn("filename*=UTF-8''", r.getheader("Content-Disposition"))
        self.assertEqual([n for n in os.listdir(os.path.join(d.root, "pics")) if n.endswith(".part")], [])
        self.assertEqual(d.upload("nowhere", "x.txt", b"x")[0].status, 404)
        d.post("/api/delete", {"paths": [x["rel_path"], x2["rel_path"]]})

    def test_zip_ticket_works_once(self):
        r, x = self.d.post("/api/zip", {"paths": ["docs", "pics/photo.png", "../outside"]})
        self.assertEqual(r.status, 400)
        r, x = self.d.post("/api/zip", {"paths": ["docs", "pics/photo.png"]})
        r, body = self.d.request("GET", "/api/zip?ticket=" + x["ticket"], raw=True)
        names = sorted(zipfile.ZipFile(io.BytesIO(body)).namelist())
        self.assertEqual(names, ["docs/data.bin", "docs/drawing.svg", "docs/page.html", "docs/readme.txt", "photo.png"])
        self.assertEqual(self.d.request("GET", "/api/zip?ticket=" + x["ticket"], raw=True)[0].status, 404)

    def test_marks_follow_renames(self):
        d = self.d
        d.write("pics/keep.txt", b"k")
        self.assertEqual(d.post("/api/mark", {"path": "pics/keep.txt", "starred": True, "tag": "green"})[1]["tag"], "green")
        self.assertEqual(d.post("/api/mark", {"path": "pics/keep.txt", "tag": "pink"})[0].status, 400)
        self.assertEqual(d.post("/api/mark", {"path": "pics/none.txt", "starred": True})[0].status, 404)
        self.assertEqual([e["name"] for e in d.get("/api/smart", kind="starred")[1]["entries"]], ["keep.txt"])
        d.post("/api/rename", {"path": "pics/keep.txt", "name": "kept.txt"})
        self.assertEqual([e["name"] for e in d.get("/api/smart", kind="tag", tag="green")[1]["entries"]], ["kept.txt"])
        r, m = d.get("/api/marks")
        self.assertEqual((m["starred"], m["counts"]["green"]), (1, 1))
        d.post("/api/delete", {"paths": ["pics/kept.txt"]})
        self.assertEqual(d.get("/api/marks")[1]["starred"], 0)

    def test_a_confined_server_does_not_switch_places(self):
        self.assertEqual(self.d.post("/api/setroot", {"root": os.path.expanduser("~")})[0].status, 403)
        self.assertEqual(self.d.get("/api/roots")[1]["drives"], [])


class SignedServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Deck("--auth", password=PASSWORD)
        cls.d.write("a.txt", b"A")

    @classmethod
    def tearDownClass(cls):
        cls.d.stop()

    def setUp(self):
        self.d.cookie, self.d.csrf = "", ""

    def test_nothing_is_readable_before_signing_in(self):
        d = self.d
        r, s = d.get("/api/session")
        self.assertEqual(s, {"auth": True, "authed": False, "version": s["version"]})
        for p in ("/api/list?path=", "/api/roots", "/api/tree?path=", "/api/search?q=a", "/api/preview?path=a.txt", "/api/hash?path=a.txt",
                  "/api/marks", "/api/smart?kind=recent", "/api/download?path=a.txt", "/api/inline?path=a.txt", "/raw?path=a.txt", "/api/zip?ticket=x", "/api/cwd"):
            self.assertEqual(d.request("GET", p, raw=True)[0].status, 401, p)
        for p in ("/api/mkdir", "/api/rename", "/api/move", "/api/copy", "/api/delete", "/api/mark", "/api/zip", "/api/setroot"):
            self.assertEqual(d.post(p, {"path": "", "name": "x", "paths": ["a.txt"]})[0].status, 401, p)
        self.assertEqual(d.upload("", "x.txt", b"x")[0].status, 401)
        self.assertEqual(d.request("GET", "/", raw=True)[0].status, 200)
        self.assertEqual(os.listdir(d.root), ["a.txt"])

    def test_sign_in_cookie_csrf_and_sign_out(self):
        d = self.d
        r, x = d.post("/api/login", {"password": "wrong"})
        self.assertEqual((r.status, r.getheader("Set-Cookie")), (401, None))
        r, x = d.login()
        self.assertEqual(r.status, 200)
        cookie = r.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        self.assertTrue(x["authed"] and len(x["csrf"]) >= 24)
        self.assertEqual(d.get("/api/list", path="")[0].status, 200)
        # the cookie alone is not enough to change anything
        token = d.csrf
        d.csrf = ""
        self.assertEqual(d.post("/api/mkdir", {"path": "", "name": "no-token"})[0].status, 403)
        d.csrf = "x" * len(token)
        self.assertEqual(d.post("/api/mkdir", {"path": "", "name": "no-token"})[0].status, 403)
        self.assertEqual(d.upload("", "no-token.txt", b"x")[0].status, 403)
        d.csrf = token
        self.assertEqual(d.post("/api/mkdir", {"path": "", "name": "with-token"})[0].status, 200)
        self.assertEqual(d.post("/api/delete", {"paths": ["with-token"]})[0].status, 200)
        # a made-up cookie is nobody
        good = d.cookie
        d.cookie = good.split("=")[0] + "=" + "A" * 43
        self.assertEqual(d.get("/api/list", path="")[0].status, 401)
        d.cookie = good
        self.assertEqual(d.post("/api/logout")[0].status, 200)
        self.assertEqual(d.get("/api/list", path="")[0].status, 401)

    def test_the_password_is_stored_only_as_a_hash(self):
        d = Deck("--auth")           # no password given: one is generated and printed
        try:
            self.assertEqual(os.listdir(d.data), [])
            self.assertEqual(d.login("")[0].status, 401)
        finally:
            d.stop()
        sys.path.insert(0, os.path.dirname(SERVER))
        import server
        p = server.Password()
        p.set(PASSWORD)
        path = os.path.join(self.d.data, "probe.json")
        p.save(path)
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn(PASSWORD, raw)
        q = server.Password()
        self.assertTrue(q.load(path))
        self.assertTrue(q.verify(PASSWORD))
        self.assertFalse(q.verify(PASSWORD + "x"))
        os.remove(path)


class Guessing(unittest.TestCase):
    def test_repeated_wrong_passwords_are_locked_out(self):
        d = Deck("--auth", password=PASSWORD)
        try:
            codes = [d.post("/api/login", {"password": "guess %d" % i})[0].status for i in range(7)]
            self.assertEqual(codes[:5], [401] * 5)
            self.assertEqual(codes[5:], [429, 429])
            r, x = d.login()                       # even the right password waits out the lock
            self.assertEqual(r.status, 429)
            self.assertTrue(int(r.getheader("Retry-After")) > 0)
        finally:
            d.stop()


class ReadOnly(unittest.TestCase):
    def test_nothing_can_be_changed(self):
        d = Deck("--read-only")
        try:
            d.write("a.txt", b"A")
            self.assertTrue(d.get("/api/session")[1]["readOnly"])
            for p, body in (("/api/mkdir", {"path": "", "name": "x"}), ("/api/rename", {"path": "a.txt", "name": "b.txt"}),
                            ("/api/delete", {"paths": ["a.txt"]}), ("/api/copy", {"paths": ["a.txt"], "dest_dir": ""}),
                            ("/api/move", {"paths": ["a.txt"], "dest_dir": ""}), ("/api/mark", {"path": "a.txt", "starred": True})):
                self.assertEqual(d.post(p, body)[0].status, 403, p)
            self.assertEqual(d.upload("", "x.txt", b"x")[0].status, 403)
            self.assertEqual(os.listdir(d.root), ["a.txt"])
            self.assertEqual(d.get("/api/list", path="")[0].status, 200)
            r, x = d.post("/api/zip", {"paths": ["a.txt"]})
            self.assertEqual(d.request("GET", "/api/zip?ticket=" + x["ticket"], raw=True)[0].status, 200)
        finally:
            d.stop()


class Places(unittest.TestCase):
    def test_only_home_and_the_drives_can_be_opened(self):
        d = Deck(root=False)                 # no --root: starts in the home folder, read here and never written
        try:
            r, roots = d.get("/api/roots")
            self.assertTrue(roots["home"] and roots["drives"])
            self.assertEqual(d.post("/api/setroot", {"root": d.tmp})[0].status, 400)
            self.assertEqual(d.post("/api/setroot", {"root": roots["drives"][0]})[0].status, 200)
            self.assertEqual(d.post("/api/setroot", {"root": roots["home"]})[0].status, 200)
        finally:
            d.stop()


EMBED_CODE = r"""
import sys, threading, json, http.client
sys.path.insert(0, %r)
import server
server.ROOT = %r
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def call(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    r.read()
    return r.status

# what a proxying host forwards: its own Origin, and a Host that is this loopback port
h = {"X-FileDeck": "1", "Content-Type": "application/json", "Origin": "http://deck.example:9000"}
print(call("GET", "/api/session"), call("GET", "/api/list?path="),
      call("POST", "/api/mkdir", json.dumps({"path": "", "name": "made"}), h),
      call("POST", "/api/mkdir", json.dumps({"path": "", "name": "forged"}), {"Content-Type": "application/json"}))
"""


class Embedded(unittest.TestCase):
    """A host page may import this module and serve Handler itself behind its own proxy."""

    def test_handler_works_without_main(self):
        code = EMBED_CODE
        tmp = tempfile.mkdtemp(prefix="filedeck-embed-")
        try:
            out = subprocess.run([sys.executable, "-c", code % (os.path.dirname(SERVER), tmp)], capture_output=True, text=True, timeout=30,
                                 env=dict(os.environ, FILEDECK_DATA=tmp))
            self.assertEqual(out.stdout.split(), ["200", "200", "200", "403"], out.stderr)
            self.assertEqual(sorted(n for n in os.listdir(tmp) if not n.endswith(".json")), ["made"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class StartUp(unittest.TestCase):
    def run_server(self, *flags):
        return subprocess.run([sys.executable, SERVER] + list(flags), capture_output=True, text=True, timeout=20)

    def test_flag_conflicts_are_refused(self):
        self.assertNotEqual(self.run_server("--auth", "--no-auth").returncode, 0)
        self.assertNotEqual(self.run_server("--cert", "x.pem").returncode, 0)
        self.assertNotEqual(self.run_server("--root", os.path.join(tempfile.gettempdir(), "no-such-folder-filedeck")).returncode, 0)

    def test_network_listening_requires_sign_in_by_default(self):
        d = Deck("--host", "0.0.0.0")
        try:
            self.assertEqual(d.get("/api/session")[1], {"auth": True, "authed": False, "version": d.get("/api/session")[1]["version"]})
            self.assertEqual(d.get("/api/list", path="")[0].status, 401)
        finally:
            d.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)

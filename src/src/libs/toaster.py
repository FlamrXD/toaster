"""Drive access, one-renderer-at-a-time lock, and the render job."""
import collections, datetime as dt, io, os, shlex, shutil, signal, socket, subprocess, sys, threading, time, uuid
from pathlib import Path
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaInMemoryUpload, MediaIoBaseDownload
from .gdrive.auth import get_drive_service

COMPILED = getattr(sys, "frozen", False)   # True in a PyInstaller build
BASE = Path.home() / ".toaster" if COMPILED else Path(__file__).resolve().parents[2]
WORK = Path.home() / ".toaster"          # not /tmp, which is often held in RAM
LOCK, STALE, BEAT, CHUNK = ".render.lock", 600, 30, 8 * 1024 * 1024
FIELDS = "id,name,mimeType,size,createdTime,modifiedTime,md5Checksum,properties"

class Abort(Exception): pass

def stamp(s): return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
def prop(s): return str(s).encode()[:90].decode(errors="ignore")   # Drive caps property size

class Drive:
    def __init__(self, folder=""):
        self.folder, self.local, self.auth = folder, threading.local(), threading.Lock()

    def files(self):                      # one client per thread (not thread safe)
        if not hasattr(self.local, "svc"):
            with self.auth:
                try: self.local.svc = get_drive_service()
                except RefreshError:
                    os.remove("token.json"); self.local.svc = get_drive_service()
        return self.local.svc.files()

    def connect(self):
        if not self.folder:
            q = "name='Toaster' and mimeType='application/vnd.google-apps.folder' and trashed=false"
            found = self.files().list(q=q, fields="files(id)").execute()["files"]
            self.folder = (found[0] if found else self.files().create(body={
                "name": "Toaster", "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute())["id"]
        return self.files().get(fileId=self.folder, fields="name", supportsAllDrives=True).execute()["name"]

    def list(self):
        out, page = [], None
        while True:
            r = self.files().list(q=f"'{self.folder}' in parents and trashed=false", pageSize=1000,
                pageToken=page, fields=f"nextPageToken,files({FIELDS})",
                supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
            out += r["files"]; page = r.get("nextPageToken")
            if not page: return out

    def upload(self, path, props=None, progress=lambda f: None):
        media = MediaFileUpload(str(path), chunksize=CHUNK, resumable=True)
        req = self.files().create(body={"name": Path(path).name, "parents": [self.folder],
            "properties": props or {}}, media_body=media, fields=FIELDS, supportsAllDrives=True)
        res = None
        while res is None:
            status, res = req.next_chunk(num_retries=5)
            progress(status.progress() if status else 1.0)
        return res

    def download(self, fid, dest, progress=lambda f: None):
        part = Path(f"{dest}.part")
        with open(part, "wb") as fh:
            d = MediaIoBaseDownload(fh, self.files().get_media(fileId=fid, supportsAllDrives=True), chunksize=CHUNK)
            done = False
            while not done:
                status, done = d.next_chunk(num_retries=5)
                progress(status.progress() if status else 1.0)
        part.replace(dest)

    def mark(self, fid, **props):
        self.files().update(fileId=fid, body={"properties": props}, supportsAllDrives=True).execute()

    def trash(self, fid):
        self.files().update(fileId=fid, body={"trashed": True}, supportsAllDrives=True).execute()

class Lock:
    """Each renderer posts a claim file. The oldest live claim wins; a claim with no
    heartbeat for STALE seconds is ignored (its computer crashed or went to sleep)."""
    def __init__(self, drive):
        self.d, self.id, self.lost, self.info = drive, None, threading.Event(), {}
        self.stop = threading.Event()
        self.cancelled = threading.Event()

    def claims(self):
        return [f for f in self.d.list() if f["name"] == LOCK]

    def acquire(self, job):
        if any(time.time() - stamp(c["modifiedTime"]) < STALE for c in self.claims()): return False
        self.info = {"device": prop(socket.gethostname()), "job": job, "progress": "starting"}
        mine = self.d.files().create(body={"name": LOCK, "parents": [self.d.folder], "properties": self.info},
            media_body=MediaInMemoryUpload(b"0", mimetype="text/plain"), fields=FIELDS,
            supportsAllDrives=True).execute()
        self.id, self.born, self.ok = mine["id"], mine["createdTime"], time.time()
        time.sleep(5)                     # let a simultaneous claim become visible
        if not self._winning():
            self.release(); return False
        self.lost.clear(); self.cancelled.clear(); self.stop.clear()
        threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _winning(self):
        claims = self.claims()
        me = next((c for c in claims if c["id"] == self.id), None)
        if not me: return False
        now = stamp(me["modifiedTime"])   # server time, so PC clocks don't matter
        live = [c for c in claims if now - stamp(c["modifiedTime"]) < STALE]
        return min(live + [me], key=lambda c: (c["createdTime"], c["id"]))["id"] == self.id

    def _beat(self):
        n = 0
        while not self.stop.wait(BEAT):
            if time.time() - self.ok > STALE - 120: return self.lost.set()
            try:
                n += 1
                self.d.files().update(fileId=self.id, body={"properties": self.info},
                    media_body=MediaInMemoryUpload(str(n).encode(), mimetype="text/plain"),
                    supportsAllDrives=True).execute()
                if not self._winning(): return self.lost.set()
                self.ok = time.time()
                if not any(f["id"] == self.info["job"] for f in pending(self.d.list())):
                    self.cancelled.set(); return self.lost.set()
            except HttpError as e:
                if e.resp.status == 404: return self.lost.set()
            except Exception: pass        # network blip: retry until the deadline above

    def release(self):
        self.stop.set()
        if self.id:
            try: self.d.files().delete(fileId=self.id, supportsAllDrives=True).execute()
            except Exception: pass        # it expires on its own
            self.id = None

def find_blender():
    mac = "/Applications/Blender.app/Contents/MacOS/Blender"
    win = sorted(Path(os.environ.get("ProgramFiles", "C:/Program Files")).glob("Blender Foundation/*/blender.exe"))
    return shutil.which("blender") or (mac if os.path.exists(mac) else str(win[-1]) if win else "")

def pending(files):
    return sorted((f for f in files if f["name"].lower().endswith(".blend")
        and f.get("properties", {}).get("status") not in ("failed", "rendered", "cancelled")), key=lambda f: f["createdTime"])

class Renderer(threading.Thread):
    def __init__(self, drive, say):
        super().__init__(daemon=True)
        self.d, self.blender, self.say = drive, None, say   # say(text, fraction or None)
        self.quit, self.proc, self.lock = threading.Event(), None, Lock(drive)

    def check(self):
        if self.quit.is_set() or self.lock.lost.is_set(): raise Abort

    def step(self, text, frac=None):
        self.check()
        self.lock.info["progress"] = prop(text + (f" {frac:.0%}" if frac is not None else ""))
        self.say(text, frac)

    def stop(self):
        self.quit.set(); self.kill()

    def kill(self):
        p = self.proc
        if p and p.poll() is None:
            if os.name == "nt": p.kill()
            else: os.killpg(p.pid, signal.SIGKILL)

    def run(self):
        while not self.quit.is_set():
            try:
                from .blender import ensure
                self.lock.lost.clear()
                self.blender = ensure(self.step)   # before taking the lock
                jobs = pending(self.d.list())
                if not jobs: self.say("Watching for new .blend files", None)
                elif self.lock.acquire(jobs[0]["id"]):
                    try:   # look again: another device may have just finished it
                        job = next((f for f in pending(self.d.list()) if f["id"] == jobs[0]["id"]), None)
                        if job: self.render(job)
                    finally: self.lock.release()
                    continue
                else: self.say("Waiting: another computer is rendering", None)
            except Abort: self.say("Cancelled by the client" if self.lock.cancelled.is_set()
                                   else "Render stopped. The .blend file is still in Drive.", None)
            except Exception as e: self.say(f"Problem, will retry: {e}", None)
            self.quit.wait(15)

    def render(self, job):
        folder = WORK / "job"
        shutil.rmtree(folder, ignore_errors=True); (folder / "out").mkdir(parents=True)
        name = Path(job["name"].replace("\\", "/")).name
        blend = folder / name
        self.d.download(job["id"], blend, lambda f: self.step(f"Downloading {name}", f))
        cmd = [self.blender] if os.path.exists(self.blender) else shlex.split(self.blender)
        # -Y stops scripts inside a .blend from running on this computer
        cmd += ["-b", "-Y", "--python-exit-code", "1", str(blend), "--python",
                str(Path(__file__).with_name("render_script.py")), "--", str(folder / "out"), blend.stem]
        self.step(f"Rendering {name}")
        tail = collections.deque(maxlen=20)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", start_new_session=True)
        def watch():   # Blender can be silent for minutes, so watch the lock separately
            while self.proc.poll() is None:
                if self.lock.lost.is_set() or self.quit.is_set(): self.kill()
                time.sleep(1)
        threading.Thread(target=watch, daemon=True).start()
        try:
            for line in self.proc.stdout:
                tail.append(line.strip())
                if line.startswith("TOASTER "):
                    i, n = map(int, line.split()[1:3])
                    self.step(f"Rendering {name}, frame {i}/{n}", min(i / n, 1))
            code = self.proc.wait()
        finally: self.kill()
        self.check()
        outputs = [p for p in (folder / "out").iterdir() if p.is_file()]
        if code or not outputs:
            why = next((l for l in reversed(tail) if "Error" in l), tail[-1] if tail else "no output")
            self.d.mark(job["id"], status="failed", error=prop(why))
            return self.say(f"{name} failed: {why}", None)
        if not any(f["id"] == job["id"] for f in pending(self.d.list())):
            return self.say(f"{name} was cancelled", None)
        for p in outputs:
            res = self.d.upload(p, {"kind": "render", "source": prop(name)},
                                lambda f: self.step(f"Uploading {p.name}", f))
            if int(res["size"]) != p.stat().st_size: raise IOError("upload size mismatch")
        now = next((f for f in self.d.list() if f["id"] == job["id"]), None)
        if now and now.get("md5Checksum") == job.get("md5Checksum"):   # not replaced meanwhile
            self.d.mark(job["id"], status="rendered")
            try: self.d.trash(job["id"])   # only the owner may; their client app retries
            except HttpError: pass
        shutil.rmtree(folder, ignore_errors=True)
        self.say(f"Finished {name}", 1.0)

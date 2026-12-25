"""Toaster Client: upload .blend files, cancel them, download finished renders."""
import asyncio, json, queue, subprocess, sys, threading, time
from pathlib import Path
import slint
from googleapiclient.errors import HttpError
from libs import settings
from libs.toaster import COMPILED, BASE, WORK, LOCK, STALE, Abort, stamp

UI = slint.load_file(Path(__file__).with_name("client.slint"))
# Slint has no file chooser, so a short-lived helper process shows the system one
def pick_files():
    import tkinter, tkinter.filedialog
    root = tkinter.Tk(); root.withdraw()
    paths = tkinter.filedialog.askopenfilenames(filetypes=[("Blender", "*.blend")])
    Path(sys.argv[2]).write_text(json.dumps(list(paths)), encoding="utf-8")

class Client:
    def __init__(self, paths):
        paths = [str(Path(p).resolve()) for p in paths]
        self.cfg, self.drive = settings.load()
        try: self.state = json.loads((WORK / "state.json").read_text())
        except (OSError, ValueError): self.state = {"seen": [], "saved": []}
        self.events, self.jobs = queue.Queue(), queue.Queue()
        self.rows, self.drawn, self.asking = {}, None, []
        self.cancelled, self.confirm = set(), None
        self.ui = UI.App()
        self.ui.footer = "Connecting to Google Drive…"
        self.ui.browse, self.ui.answer, self.ui.act = self.browse, self.answer, self.act
        self.add(paths)
        threading.Thread(target=self.poll, daemon=True).start()
        threading.Thread(target=self.transfer, daemon=True).start()

    def save_state(self): (WORK / "state.json").write_text(json.dumps(self.state))

    def browse(self):
        def pick():
            try:
                result = WORK / "picked.json"   # a windowless Windows app has no stdout
                me = [sys.executable] if COMPILED else [sys.executable, str(Path(__file__).resolve())]
                subprocess.run(me + ["--pick", str(result)], check=True)
                self.events.put(("add", json.loads(result.read_text(encoding="utf-8"))))
            except Exception:
                self.events.put(("footer", "Couldn't open the file chooser. Install python3-tk."))
        threading.Thread(target=pick, daemon=True).start()

    # A row is (name, info, progress, button, on_button, second_button, on_second)
    def add(self, paths):
        for p in paths:
            if not p.lower().endswith(".blend"):
                self.ui.footer = f"Skipped {Path(p).name}: not a .blend file"
                continue
            self.cancelled.discard(p)
            self.rows["up:" + p] = (Path(p).name, "Queued for upload", 0, "Cancel", lambda p=p: self.cancel_upload(p))
            self.jobs.put(("up", p, None))

    def cancel_upload(self, path):
        self.cancelled.add(path); self.rows.pop("up:" + path, None)

    def ask_delete(self, fid, name):
        self.confirm = lambda: self.delete(fid, name)
        self.ui.question, self.ui.yes_text = f"Delete {name} from Drive? This also stops its render.", "Delete"

    def delete(self, fid, name):
        self.rows[fid] = (name, "Cancelling…", -1, "", None)
        def work():
            try:
                try: self.drive.trash(fid)
                except HttpError:          # not ours: flag it, and its owner's client removes it
                    self.drive.mark(fid, status="cancelled")
            except Exception as e: self.events.put(("footer", f"Couldn't delete {name}: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def retry(self, fid):
        threading.Thread(target=self.drive.mark, args=(fid,), kwargs={"status": None, "error": None}, daemon=True).start()

    def download(self, f):
        folder = Path(self.cfg["App"].get("downloads") or Path.home() / "Downloads")
        name = Path(f["name"].replace("\\", "/")).name
        dest, n = folder / name, 1
        while dest.exists():
            dest = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"; n += 1
        self.rows[f["id"]] = (name, "Queued for download", 0, "", None)
        self.jobs.put(("down", str(dest), f["id"]))

    def answer(self, yes):
        if self.confirm:
            action, self.confirm = self.confirm, None
            if yes: action()
        else:
            for f in self.asking:
                self.state["seen"].append(f["id"])
                if yes: self.download(f)
            self.asking = []; self.save_state()
        self.ui.question = ""

    def act(self, key, second):
        row, i = self.rows.get(key), 6 if second else 4
        if row and len(row) > i and row[i]: row[i]()

    def transfer(self):                    # one transfer at a time keeps memory flat
        while True:
            kind, path, fid = self.jobs.get()
            key, name = ("up:" + path if kind == "up" else fid), Path(path).name
            def say(text, frac=-1):
                button = ("Cancel", lambda: self.cancel_upload(path)) if kind == "up" and 0 <= frac else ("", None)
                self.events.put(("row", key, (name, text, frac, *button)))
            def uploading(f):
                if path in self.cancelled: raise Abort
                say(f"Uploading {f:.0%}", f)
            try:
                if kind == "up":
                    if path not in self.cancelled: self.drive.upload(path, progress=uploading)
                    self.events.put(("drop", key))
                else:
                    Path(path).parent.mkdir(parents=True, exist_ok=True)
                    self.drive.download(fid, path, lambda f: say(f"Downloading {f:.0%}", f))
                    self.events.put(("saved", fid)); say("Downloaded at .toaster/job/out/")
            except Abort: self.events.put(("drop", key))
            except Exception as e: say(f"Failed: {e}")

    def poll(self):
        connected = False
        while True:
            try:
                if not connected:
                    self.events.put(("connected", self.drive.connect())); connected = True
                files = self.drive.list()
                for f in files:
                    if f.get("properties", {}).get("status") in ("rendered", "cancelled"):
                        try: self.drive.trash(f["id"])
                        except Exception: pass
                self.events.put(("files", files))
            except FileNotFoundError: self.events.put(("footer", f"Put client_secrets.json in {BASE}"))
            except Exception as e: self.events.put(("footer", f"Drive: {e}"))
            time.sleep(15)

    def show(self, files):
        claim = next((f["properties"] for f in files if f["name"] == LOCK and f.get("properties")
                      and time.time() - stamp(f["modifiedTime"]) < STALE), {})
        keep, new = set(), []
        for f in files:
            name, props, key = f["name"], f.get("properties", {}), f["id"]
            if name.lower().endswith(".blend"):
                if props.get("status") in ("rendered", "cancelled"): continue
                ask = lambda k=key, n=name: self.ask_delete(k, n)
                if props.get("status") == "failed":
                    row = (name, "Failed: " + props.get("error", ""), -1, "Delete", ask,
                           "Retry", lambda k=key: self.retry(k))
                elif claim.get("job") == key:
                    row = (name, f"On {claim.get('device')}: {claim.get('progress')}", -1, "Cancel", ask)
                else: row = (name, "Waiting to render", -1, "Cancel", ask)
            elif props.get("kind") == "render" or f["mimeType"].startswith("video/"):
                saved = key in self.state["saved"]
                row = (name, "Downloaded" if saved else "Finished render", -1,
                       "Download again" if saved else "Download", lambda f=f: self.download(f))
                if not saved and key not in self.state["seen"]: new.append(f)
                if key in self.rows and self.rows[key][1].startswith(("Queued", "Downloading")): row = self.rows[key]
            else: continue
            self.rows[key] = row; keep.add(key)
        for key in list(self.rows):
            if key not in keep and not key.startswith("up:"): del self.rows[key]
        if new and not self.confirm:
            self.asking = new
            what = f"{new[0]['name']} is ready." if len(new) == 1 else f"{len(new)} finished renders are ready."
            self.ui.question, self.ui.yes_text = what + " Download?", "Download"

    async def pump(self):
        while True:
            while not self.events.empty():
                kind, *a = self.events.get()
                if kind == "files": self.show(a[0])
                elif kind == "add": self.add(a[0])
                elif kind == "row": self.rows[a[0]] = a[1]
                elif kind == "drop": self.rows.pop(a[0], None)
                elif kind == "footer": self.ui.footer = a[0][:160]
                elif kind == "saved": self.state["saved"].append(a[0]); self.save_state()
                elif kind == "connected":
                    settings.save(self.cfg, self.drive)
                    self.ui.footer = f"Connected to Drive folder “{a[0]}”"
            view = [(k, v[0], v[1], v[2], v[3], v[5] if len(v) > 5 else "") for k, v in self.rows.items()]
            if view != self.drawn:
                self.drawn = view
                self.ui.rows = slint.ListModel([UI.Row(key=k, name=n, info=i, progress=float(p), action=a, extra=x)
                                                for k, n, i, p, a, x in view])
            await asyncio.sleep(0.2)

if __name__ == "__main__":
    if sys.argv[1:2] == ["--pick"]:
        pick_files(); sys.exit()
    app = Client(sys.argv[1:])
    app.ui.show()
    slint.run_event_loop(app.pump())

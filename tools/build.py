"""Build both apps for this computer: python tools/build.py"""
import os, shutil, subprocess, sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
app, dist = root / "src/src", root / "dist"
secrets = next((p for p in (root / "src/client_secrets.json", app / "client_secrets.json") if p.exists()), None)
if not os.environ.get("CLIENT_SECRETS"):
    if not secrets: sys.exit("Put client_secrets.json in src/ or set CLIENT_SECRETS")
    os.environ["CLIENT_SECRETS"] = secrets.read_text(encoding="utf-8")
subprocess.run([sys.executable, str(root / "tools/embed_secrets.py")], check=True)
shutil.rmtree(dist, ignore_errors=True)

mac, win = sys.platform == "darwin", sys.platform == "win32"
def build(name, script, slint, extra):
    data = [(app / slint, "."), (app / "libs/widgets.slint", "libs"), (app / "libs/render_script.py", "libs")]
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", name,
           "--distpath", str(dist), "--workpath", str(root / "build"), "--specpath", str(root / "build"),
           "--paths", str(app), "--collect-all", "slint", "--collect-data", "googleapiclient",
           "--collect-data", "certifi"]
    for source, folder in data: cmd += ["--add-data", f"{source}{os.pathsep}{folder}"]
    subprocess.run(cmd + extra + [str(app / script)], check=True)

# macOS wants a .app folder for windowed programs; elsewhere a single file is handiest
build("ToasterClient", "client.py", "client.slint", ["--windowed", "--onedir" if mac else "--onefile"])
# the server keeps a console so --render-no-ui can print
build("ToasterServer", "server.py", "server.slint",
      ["--onefile"] + (["--hide-console", "hide-early"] if win else []))

# zip on macOS, tar on Linux: both keep the "can run" permission
out = root / "release"; shutil.rmtree(out, ignore_errors=True); out.mkdir()
if mac:
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(dist / "ToasterClient.app"), str(out / "ToasterClient-mac.zip")], check=True)
    subprocess.run(["ditto", "-c", "-k", str(dist / "ToasterServer"), str(out / "ToasterServer-mac.zip")], check=True)
elif win:
    for f in dist.glob("*.exe"): shutil.copy(f, out)
else:
    subprocess.run(["tar", "-czf", str(out / "Toaster-linux.tar.gz"), "-C", str(dist), "ToasterClient", "ToasterServer"], check=True)
print("Done. Your apps are in", out)

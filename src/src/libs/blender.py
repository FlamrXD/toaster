"""Keeps the newest official Blender for this computer in ~/.toaster/blender."""
import hashlib, platform, re, shutil, ssl, subprocess, tarfile, time, urllib.request, zipfile
import certifi
from .toaster import WORK, find_blender

ROOT, SITE = WORK / "blender", "https://download.blender.org/release/"
checked = 0

def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Toaster/1.0"}),
        timeout=60, context=ssl.create_default_context(cafile=certifi.where()))

def text(url):
    with fetch(url) as r: return r.read().decode()

def suffix():
    arm = platform.machine().lower() in ("arm64", "aarch64")
    return {"Linux": None if arm else "-linux-x64.tar.xz",
            "Windows": f"-windows-{'arm64' if arm else 'x64'}.zip",
            "Darwin": "-macos-arm64.dmg" if arm else None}.get(platform.system())

def latest(end):
    series = {(int(a), int(b)) for a, b in re.findall(r"Blender(\d+)\.(\d+)/", text(SITE))}
    for a, b in sorted(series, reverse=True)[:4]:
        url = f"{SITE}Blender{a}.{b}/"
        patches = {int(p) for p in re.findall(rf"blender-{a}\.{b}\.(\d+)\.sha256", text(url))}
        for p in sorted(patches, reverse=True):
            v = f"{a}.{b}.{p}"
            sums, name = text(f"{url}blender-{v}.sha256").split(), f"blender-{v}{end}"
            if name in sums: return v, url + name, sums[sums.index(name) - 1]
    raise IOError("no Blender download found")

def exe(folder):
    for pattern in ("*/blender", "*/blender.exe", "Blender.app/Contents/MacOS/Blender"):
        for p in folder.glob(pattern):
            if p.is_file(): return str(p)

def installed():
    found = [d for d in ROOT.glob("*") if re.fullmatch(r"\d+\.\d+\.\d+", d.name) and exe(d)]
    return sorted(found, key=lambda d: tuple(map(int, d.name.split("."))))

def ensure(report):
    global checked
    end, have = suffix(), installed()
    if not end:                      # Intel Mac, ARM Linux: no official current build
        if find_blender(): return find_blender()
        raise IOError("No official Blender for this computer. Install Blender yourself.")
    if have and time.time() - checked < 6 * 3600: return exe(have[-1])
    try:
        version, url, digest = latest(end)
        if not (have and have[-1].name == version): install(version, url, digest, report)
        checked = time.time()
    except OSError:
        if not have: raise           # offline: carry on with what we already have
    return exe(installed()[-1])

def install(version, url, digest, report):
    ROOT.mkdir(parents=True, exist_ok=True)
    part, tmp, final = ROOT / "download.part", ROOT / "unpack", ROOT / version
    shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir()
    sha, got = hashlib.sha256(), 0
    with fetch(url) as r, open(part, "wb") as f:
        total = int(r.headers["Content-Length"])
        while chunk := r.read(1 << 20):
            f.write(chunk); sha.update(chunk); got += len(chunk)
            report(f"Downloading Blender {version}", got / total)
    if sha.hexdigest() != digest: raise IOError("Blender download was corrupted")
    report(f"Unpacking Blender {version}")
    if url.endswith(".zip"):
        with zipfile.ZipFile(part) as z: z.extractall(tmp)
    elif url.endswith(".dmg"):
        mount = ROOT / "mount"
        subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(part)], check=True)
        try: subprocess.run(["cp", "-R", str(mount / "Blender.app"), str(tmp)], check=True)
        finally: subprocess.run(["hdiutil", "detach", str(mount)])
    else:
        with tarfile.open(part) as t: t.extractall(tmp, filter="data")
    shutil.rmtree(final, ignore_errors=True); tmp.rename(final); part.unlink()
    for old in installed():
        if old != final: shutil.rmtree(old, ignore_errors=True)

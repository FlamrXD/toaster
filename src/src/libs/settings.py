"""config.ini handling shared by the client and the server."""
import configparser, os
from .toaster import BASE, WORK, Drive

def load():
    WORK.mkdir(exist_ok=True); os.chdir(BASE)
    cfg = configparser.ConfigParser(); cfg.read("config.ini")
    for s in ("GoogleDrive", "App"):
        if s not in cfg: cfg[s] = {}
    try: from .gdrive.embedded import FOLDER_ID
    except ImportError: FOLDER_ID = ""
    return cfg, Drive(cfg["GoogleDrive"].get("folder_id") or FOLDER_ID)

def save(cfg, drive):
    cfg["GoogleDrive"]["folder_id"] = drive.folder
    with open("config.ini", "w") as f: cfg.write(f)

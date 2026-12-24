"""Build step: turn the CLIENT_SECRETS env var into a scrambled Python module.
This stops casual snooping only; a determined person can still recover it."""
import json, os, zlib
from pathlib import Path

config = json.loads(os.environ["CLIENT_SECRETS"])
data = zlib.compress(json.dumps(config).encode())
key = os.urandom(len(data))
blob = bytes(a ^ b for a, b in zip(data, key))
out = Path(__file__).resolve().parents[1] / "src/src/libs/gdrive/embedded.py"
out.write_text(f"""import json, zlib
FOLDER_ID = {os.environ.get("DRIVE_FOLDER_ID", "")!r}
def client_config():
    return json.loads(zlib.decompress(bytes(a ^ b for a, b in zip({blob!r}, {key!r}))))
""")
print("embedded.py written")

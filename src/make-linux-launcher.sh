#!/bin/sh
# Creates a "Toaster Client" icon on the desktop; drag .blend files onto it.
dir=$(cd "$(dirname "$0")" && pwd)
out="$HOME/Desktop/ToasterClient.desktop"
printf '[Desktop Entry]\nType=Application\nName=Toaster Client\nExec="%s" "%s/src/client.py" %%F\nTerminal=false\n' "$(command -v python3)" "$dir" > "$out"
chmod +x "$out"

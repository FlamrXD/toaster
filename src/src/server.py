"""Toaster Server: renders .blend files from Drive. Add --render-no-ui to run in a terminal."""
import argparse, asyncio, queue, signal, time
from pathlib import Path
from libs import settings
from libs.toaster import BASE, Renderer

def shutdown(renderer):
    if renderer:
        renderer.stop(); renderer.join(10); renderer.lock.release()

def connect(cfg, drive, report):
    while True:
        try:
            name = drive.connect(); settings.save(cfg, drive)
            return report(f"Connected to Drive folder “{name}”")
        except FileNotFoundError: raise SystemExit(f"Put client_secrets.json in {BASE}")
        except Exception as e:
            report(f"Drive: {e}. Retrying."); time.sleep(15)

def headless():
    cfg, drive = settings.load()
    last = None
    def say(text, frac=None):            # print changes only, progress in 10% steps
        nonlocal last
        key = (text, None if frac is None else int(frac * 10))
        if key != last:
            last = key
            print(time.strftime("%H:%M:%S"), text, "" if frac is None else f"{frac:.0%}", flush=True)
    def interrupt(*_): raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    renderer = None
    try:
        connect(cfg, drive, say)
        renderer = Renderer(drive, say); renderer.start()
        while renderer.is_alive(): time.sleep(1)
    except KeyboardInterrupt: print("Stopping…", flush=True)
    finally: shutdown(renderer)

def gui():
    import slint, threading          # imported here so --render-no-ui never loads the GUI
    UI = slint.load_file(Path(__file__).with_name("server.slint"))
    cfg, drive = settings.load()
    events, ui, current = queue.Queue(), UI.App(), None
    ui.status, ui.footer, ui.running = "Starting…", "Connecting to Google Drive…", False
    ready = threading.Event()

    def start():
        nonlocal current
        if current and current.is_alive(): return
        current = Renderer(drive, lambda t, f: events.put((t, f)))
        current.start(); ui.running = True
    def toggle():
        if ui.running: current.stop(); ui.running = False
        elif ready.is_set(): start()
    ui.toggle = toggle

    def first():
        try:
            connect(cfg, drive, lambda t: events.put(("footer", t))); ready.set()
        except SystemExit as e: events.put(("footer", str(e)))
    threading.Thread(target=first, daemon=True).start()

    async def pump():
        started = False
        while True:
            if ready.is_set() and not started: start(); started = True
            while not events.empty():
                item = events.get()
                if item[0] == "footer": ui.footer = item[1][:160]
                else: ui.status, ui.progress = item[0][:200], item[1] or 0
            await asyncio.sleep(0.2)

    ui.show()
    try: slint.run_event_loop(pump())
    finally: shutdown(current)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-no-ui", action="store_true", help="render in the terminal, without a window")
    headless() if parser.parse_args().render_no_ui else gui()

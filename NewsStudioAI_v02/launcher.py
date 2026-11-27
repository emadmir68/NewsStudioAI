import os, sys, threading, time, webbrowser
from urllib.request import urlopen

import uvicorn
import app

HOST, PORT = "127.0.0.1", 8765
BASE_URL = f"http://{HOST}:{PORT}"


def run_server():
    uvicorn.run(app.app, host=HOST, port=PORT, log_level="warning")


def server_ready(timeout: float = 0.6) -> bool:
    """True only when the News Studio AI API answers its health endpoint."""
    try:
        with urlopen(f"{BASE_URL}/api/health", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def wait_for_server(seconds: float = 30.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if server_ready():
            return True
        time.sleep(0.25)
    return server_ready()


if __name__ == "__main__":
    already_running = server_ready()
    if not already_running:
        threading.Thread(target=run_server, daemon=True).start()
        ready = wait_for_server(30)
    else:
        ready = True
    if "--server-only" in sys.argv or os.environ.get("NEWS_STUDIO_SERVER_ONLY") == "1":
        if not ready:
            print("News Studio AI failed to start its local API (is port 8765 used by another program?)")
            sys.exit(1)
        print(f"News Studio AI server is running at {BASE_URL}")
        while True:
            time.sleep(60)
    if not ready:
        print("Warning: the local server did not report ready in time; opening the window anyway.")
    try:
        import webview
        window = webview.create_window(
            "News Studio AI",
            BASE_URL,
            width=1500,
            height=960,
            min_size=(1050, 700),
            text_select=True
        )
        webview.start(gui="edgechromium")
    except Exception:
        webbrowser.open(BASE_URL)
        print(f"News Studio AI is running at {BASE_URL}")
        print("Close this console to stop the local server.")
        while True:
            time.sleep(60)

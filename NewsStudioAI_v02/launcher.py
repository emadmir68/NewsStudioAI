import os, socket, sys, threading, time, webbrowser
import uvicorn
import app

DEFAULT_PORT = 8765
PORT_ATTEMPTS = 20
SERVER_START_TIMEOUT = 15

def free_port(start=DEFAULT_PORT, attempts=PORT_ATTEMPTS):
    """Return the first free local port, so a busy 8765 no longer crashes startup."""
    for port in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    return start

def wait_until_ready(port, error_box, timeout=SERVER_START_TIMEOUT):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if error_box:
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False

def main():
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    server_error = []

    def run_server():
        try:
            uvicorn.run(app.app, host="127.0.0.1", port=port, log_level="warning")
        except Exception as exc:
            server_error.append(exc)

    if "--server-only" in sys.argv or os.environ.get("NEWS_STUDIO_SERVER_ONLY") == "1":
        threading.Thread(target=run_server, daemon=True).start()
        print(f"News Studio AI server is running at {url}")
        print("Close this console to stop the local server.")
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            return
    threading.Thread(target=run_server, daemon=True).start()
    if not wait_until_ready(port, server_error):
        if server_error:
            print("News Studio AI server failed to start:", server_error[0])
        else:
            print(f"News Studio AI server did not become ready on {url} within {SERVER_START_TIMEOUT} seconds.")
        raise SystemExit(1)
    try:
        import webview
        webview.create_window(
            "News Studio AI",
            url,
            width=1500,
            height=960,
            min_size=(1050, 700),
            text_select=True
        )
        webview.start(gui="edgechromium")
    except Exception:
        webbrowser.open(url)
        print(f"News Studio AI is running at {url}")
        print("Close this console to stop the local server.")
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            return

if __name__ == "__main__":
    main()

"""Small local web page for skipping objects. Run: python gui.py"""
import json, secrets, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import skip

TOKEN = secrets.token_urlsafe(24)
PAGE = Path(__file__).with_name("gui.html")


class Session:
    printer = objs = loaded_job = None
    labelled = True
    lock = threading.Lock()

    def connect(self, ip, serial, code, remember):
        cfg = skip.load_config()
        ip, code = ip or cfg.get("ip"), code or cfg.get("code")
        serial = serial or (cfg.get("serial") if ip == cfg.get("ip") else None)
        if not code:
            raise SystemExit("Enter the access code from the printer's WLAN screen.")
        if not (ip and serial):
            ip, serial = skip.discover(ip)
        if self.printer:
            self.printer.close()
        self.printer = self.objs = None
        self.printer = skip.Printer(ip, serial, code)
        if remember:
            skip.save_config(ip, serial, code)

    def view(self):
        p = self.printer
        if not p:
            raise SystemExit("Not connected.")
        s = p.state
        if self.objs is None or (self.loaded_job != p.job and s["gcode_state"] in skip.ACTIVE):
            job = p.job
            self.objs, labelled = skip.read_objects(p.job_file(), s.get("gcode_file"))
            self.labelled, self.loaded_job = labelled != "false", job
        layer = s.get("layer_num") or 0
        return {
            "online": p.client.is_connected(), "job": self.loaded_job, "labelled": self.labelled,
            "name": s.get("subtask_name"), "state": s["gcode_state"], "active": s["gcode_state"] in skip.ACTIVE,
            "layer": layer, "total": s.get("total_layer_num"),
            "objects": [{"id": i, "name": o["name"], "box": o["box"],
                         "status": skip.status(o, i, layer, p.skipped)} for i, o in self.objs.items()],
        }

    def skip(self, ids, job):
        p = self.printer
        if not p or not p.client.is_connected():
            raise SystemExit("Not connected to the printer. Nothing was sent.")
        if job != p.job or job != self.loaded_job:
            raise SystemExit("The print changed. Check the list again. Nothing was sent.")
        if not self.labelled:
            raise SystemExit("This file was sliced without 'Label objects'. Nothing was sent.")
        if why := skip.problem(set(ids), self.objs, p.state, p.skipped):
            raise SystemExit(f"{why} Nothing was sent.")
        if not p.skip(ids):
            raise SystemExit("Sent, but the printer hasn't confirmed it. Watch the print.")


session = Session()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, kind="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        # Stops other websites from reaching this page through the browser.
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.local() or self.path != "/":
            return self.reply(404, {"error": "Not found"})
        cfg = skip.load_config()
        info = json.dumps({"token": TOKEN, "ip": cfg.get("ip", ""), "saved": bool(cfg.get("code"))})
        page = PAGE.read_text(encoding="utf-8").replace("__INFO__", info.replace("<", "\\u003c"))
        self.reply(200, page, "text/html")

    def do_POST(self):
        if not self.local() or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self.reply(403, {"error": "Forbidden"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
            with session.lock:
                if self.path == "/connect":
                    session.connect(body.get("ip", "").strip(), body.get("serial", "").strip(),
                                    body.get("code", "").strip(), body.get("remember"))
                elif self.path == "/skip":
                    session.skip(body["ids"], body["job"])
                elif self.path != "/state":
                    return self.reply(404, {"error": "Not found"})
                result = session.view()
            self.reply(200, result)
        except (SystemExit, Exception) as e:
            self.reply(400, {"error": str(e) or type(e).__name__})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Open {url}  (Ctrl+C to quit)")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

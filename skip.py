"""List and skip objects in the job a Bambu Lab printer is running (LAN + developer mode).

  python skip.py                 list objects in the current job (read-only)
  python skip.py skip 119        skip by ID or part of a name (asks first)
  python skip.py --save          remember the access code for next time
"""
import argparse, getpass, io, json, os, re, socket, ssl, subprocess, sys, time, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

import paho.mqtt.client as mqtt

CONFIG = Path.home() / ".skip-objects.json"
ACTIVE = ("RUNNING", "PAUSE")


def discover(ip=None, timeout=12):
    """Printers in LAN mode broadcast their IP and serial on UDP 2021."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", 2021))
    s.settimeout(1)
    end = time.time() + timeout
    while time.time() < end:
        try:
            data, addr = s.recvfrom(4096)
        except socket.timeout:
            continue
        m = re.search(r"^USN:\s*(\S+)", data.decode(errors="replace"), re.M)
        if m and ip in (None, addr[0]):
            return addr[0], m.group(1)
    sys.exit("No printer found on this network. Enter its IP and serial number.")


class Printer:
    def __init__(self, ip, serial, code):
        if not re.fullmatch(r"[\w.-]+", ip) or not re.fullmatch(r"\w+", serial) or not re.fullmatch(r"\w+", code):
            sys.exit("The IP, serial number or access code has invalid characters.")
        self.ip, self.serial, self.code = ip, serial, code
        self.state, self.error = {}, None
        self.job = 0  # changes whenever a different print may have started
        c = self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        c.username_pw_set("bblp", code)
        c.tls_set(cert_reqs=ssl.CERT_NONE)  # the printer's certificate is self-signed
        c.tls_insecure_set(True)
        c.on_connect, c.on_message = self._on_connect, self._on_message
        try:
            c.connect(ip, 8883, 30)
        except OSError as e:
            sys.exit(f"Could not connect to {ip}: {e}")
        c.loop_start()
        if not self.wait(lambda: "gcode_state" in self.state or self.error, 15) or self.error:
            self.close()
            sys.exit(f"Could not read printer status: {self.error or 'timed out, check the serial number'}")

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()

    def _on_connect(self, c, u, flags, rc, props=None):
        if rc.is_failure:
            self.error = str(rc)
            return
        self.job += 1
        c.subscribe(f"device/{self.serial}/report")
        self.send({"pushing": {"sequence_id": "1", "command": "pushall"}})

    def _on_message(self, c, u, msg):
        new = json.loads(msg.payload).get("print", {})
        old = dict(self.state)
        self.state.update(new)
        started = self.state.get("gcode_state") in ACTIVE and old.get("gcode_state") not in ACTIVE
        if started or self.state.get("gcode_file") != old.get("gcode_file"):
            self.job += 1

    def send(self, payload):
        return self.client.publish(f"device/{self.serial}/request", json.dumps(payload), qos=1)

    @property
    def skipped(self):
        return set(self.state.get("s_obj") or [])

    def skip(self, ids):
        """Send the skip and return whether the printer confirmed it."""
        self.send({"print": {"sequence_id": "2009", "command": "skip_objects", "obj_list": sorted(ids)}})
        return self.wait(lambda: set(ids) <= self.skipped, 20)

    @staticmethod
    def wait(cond, timeout):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.2)
        return False

    def fetch(self, path):
        # The login goes through stdin so it doesn't show up in the process list.
        r = subprocess.run(
            ["curl", "-sS", "-k", "--connect-timeout", "8", "--max-time", "300", "-K", "-",
             f"ftps://{self.ip}:990/{path}"],
            input=f'user = "bblp:{self.code}"\n'.encode(), capture_output=True)
        # The printer can drop the TLS session uncleanly after a full transfer,
        # so judge by whether the zip is intact rather than by the exit code.
        if zipfile.is_zipfile(io.BytesIO(r.stdout)):
            return r.stdout
        return None

    def job_file(self):
        names = []
        for n in (self.state.get("gcode_file"), self.state.get("subtask_name")):
            n = os.path.basename(n or "")
            if n.endswith(".3mf"):
                names.append(n)
            elif n and not n.endswith(".gcode"):
                names += [n + ".gcode.3mf", n + ".3mf"]
        for n in dict.fromkeys(names):
            for d in ("", "cache/"):
                data = self.fetch(d + quote(n))
                if data:
                    return data
        sys.exit(f"Could not download the job file (tried {names}).")


def read_objects(data, gcode_file):
    z = zipfile.ZipFile(io.BytesIO(data))
    plates = {}
    for p in ET.fromstring(z.read("Metadata/slice_info.config")).iter("plate"):
        meta = {m.get("key"): m.get("value") for m in p.iter("metadata")}
        plates[meta.get("index")] = (meta, p)
    m = re.search(r"plate_(\d+)", gcode_file or "")
    index = next(iter(plates)) if len(plates) == 1 else (m and m.group(1))
    if index not in plates:
        sys.exit(f"Can't tell which plate is printing (plates in file: {list(plates)}).")
    meta, plate = plates[index]

    objs = {int(o.get("identify_id")): {"name": o.get("name"), "last": None, "pos": "", "box": None}
            for o in plate.iter("object")}

    # Positions come from the G-code because objects can share a name.
    layer, cur = 0, None
    boxes = {}
    for line in z.read(f"Metadata/plate_{index}.gcode").decode(errors="replace").splitlines():
        if m := re.match(r"; layer num/total_layer_count: (\d+)/", line):
            layer = int(m.group(1))
        elif m := re.match(r"; start printing object, unique label id: (\d+)", line):
            cur = int(m.group(1)) if int(m.group(1)) in objs else None
            if cur is not None:
                objs[cur]["last"] = layer
        elif line.startswith("; stop printing object"):
            cur = None
        elif cur is not None and (m := re.match(r"G[123] X([\d.-]+) Y([\d.-]+).* E\.?\d", line)):
            x, y = float(m.group(1)), float(m.group(2))
            b = boxes.setdefault(cur, [x, y, x, y])
            b[:] = min(b[0], x), min(b[1], y), max(b[2], x), max(b[3], y)

    for oid, (x0, y0, x1, y1) in boxes.items():
        objs[oid]["box"] = [x0, y0, x1, y1]
        objs[oid]["pos"] = f"x={(x0 + x1) / 2:.0f} y={(y0 + y1) / 2:.0f}"
    return objs, meta.get("label_object_enabled")


def status(o, oid, layer, skipped):
    if oid in skipped:
        return "skipped"
    if o["last"] is not None and o["last"] < layer:
        return "finished"
    return "printing"


def problem(chosen, objs, state, skipped):
    """Return why these objects shouldn't be skipped, or None if it's fine."""
    if state.get("gcode_state") not in ACTIVE:
        return "Nothing is printing."
    layer = state.get("layer_num") or 0
    active = {i for i, o in objs.items() if status(o, i, layer, skipped) == "printing"}
    if not chosen:
        return "No objects chosen."
    if not chosen <= active:
        return f"Already finished or skipped: {sorted(chosen - active)}."
    if chosen == active:
        return "That's everything still printing. Stop the print instead."
    return None


def load_config():
    return json.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def save_config(ip, serial, code):
    CONFIG.write_text(json.dumps({"ip": ip, "serial": serial, "code": code}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", choices=["list", "skip"], default="list")
    ap.add_argument("objects", nargs="*", help="object IDs or parts of names")
    ap.add_argument("--ip")
    ap.add_argument("--serial")
    ap.add_argument("--save", action="store_true", help=f"store connection details in {CONFIG}")
    a = ap.parse_args()
    if a.action == "skip" and not a.objects:
        ap.error("say which object(s) to skip")

    cfg = load_config()
    ip, serial = a.ip or cfg.get("ip"), a.serial or cfg.get("serial")
    if not (ip and serial):
        ip, serial = discover(ip)
    code = os.environ.get("PRINTER_ACCESS_CODE") or cfg.get("code") or getpass.getpass("LAN access code: ")

    p = Printer(ip, serial, code)
    if a.save:
        save_config(ip, serial, code)
        print(f"Saved to {CONFIG}")

    s = p.state
    print(f"{s.get('subtask_name')}: {s['gcode_state']}, layer {s.get('layer_num')}/{s.get('total_layer_num')}, "
          f"{s.get('mc_remaining_time')} min left")
    objs, labelled = read_objects(p.job_file(), s.get("gcode_file"))

    # Re-read after the download, which can take a while.
    layer, skipped = s.get("layer_num") or 0, p.skipped
    print("\nPositions are in mm from the front-left corner of the plate.")
    print(f"{'ID':>6}  {'status':<9} {'last layer':<11} {'position':<14} name")
    for oid, o in objs.items():
        print(f"{oid:>6}  {status(o, oid, layer, skipped):<9} {str(o['last'] or '?'):<11} {o['pos']:<14} {o['name']}")
    if labelled == "false":
        print("\nThis file was sliced without 'Label objects', so skipping won't work.")
    if a.action == "list":
        return

    if labelled == "false":
        sys.exit(1)
    chosen = set()
    for q in a.objects:
        hits = [int(q)] if q.isdigit() and int(q) in objs else \
               [i for i, o in objs.items() if q.lower() in o["name"].lower()]
        if len(hits) != 1:
            sys.exit(f"\n'{q}' matches {len(hits)} objects. Use an ID. Nothing was sent.")
        chosen.add(hits[0])
    if why := problem(chosen, objs, s, skipped):
        sys.exit(f"\n{why} Nothing was sent.")

    print("\nSkipping can't be undone:")
    for i in sorted(chosen):
        print(f"  {i}  {objs[i]['name']}")
    if input("Type 'skip' to confirm: ").strip().lower() != "skip":
        sys.exit("Cancelled. Nothing was sent.")
    if p.skip(chosen):
        print("Printer confirmed the skip.")
    else:
        sys.exit("Sent, but the printer hasn't confirmed it. Watch the print and run 'list' again.")


if __name__ == "__main__":
    main()

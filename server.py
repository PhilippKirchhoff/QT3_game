#!/usr/bin/env python3
"""
Bell Fleet hardware server.

  Run:   python3 server.py
  Open:  http://localhost:8000   (tutorial first; it links to the game when finished)

The game (bell_fleet_game.html) asks this server for a measurement at two polarizer
angles. The server calls YOUR hardware functions below and sends the count back.
Needs only the Python standard library.
"""
import http.client, json, math, mimetypes, random, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# ========================= SETTINGS =========================
PORT = 8000
GROUND_TRUTH = "quantum"     # "quantum" = waveplate in, "classical" = waveplate out (scores your call)
INTEGRATION_SECONDS = 1.0    # counting time per setting
ALICE_BASE_ANGLE = 0.0       # Alice's first setting a, degrees (Bob's b = a + delta chosen in the game)

# ================= YOUR HARDWARE: quED controller over HTTP =================
QUED_IP = "169.254.15.141"   # quED controller address
QUED_PORT = 8080
LOCAL_IP = "169.254.151.41"  # this PC's address on the quED network (what you passed to curl --interface). None = let the OS choose
SETTLE_SECONDS = 2.0         # wait after moving the motors before counting (raise it if your motors are slow)
DISCARD_WINDOWS = 1          # integration windows thrown away after settling (they may contain motor motion)
COINCIDENCE_KEY = "01"       # APD0-APD1 coincidences in the quED reply

_int_ms = None

def qued(action, param, value=None):
    """One call to the quED HTTP API: http://<ip>:8080/?action=<get|set>&param=<...>&value=<...>"""
    path = f"/?action={action}&param={param}" + (f"&value={value}" if value is not None else "")
    conn = http.client.HTTPConnection(QUED_IP, QUED_PORT, timeout=10,
                                      source_address=(LOCAL_IP, 0) if LOCAL_IP else None)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", "replace")
        if resp.status != 200:
            raise RuntimeError(f"quED returned HTTP {resp.status} for {path}")
        return body
    finally:
        conn.close()

def read_counts():
    """Parse '<br>'-separated 'name: number' lines into a dict, e.g. {'Number of Measurements': 4696, '01': 109, ...}"""
    out = {}
    for item in re.split(r"<br>|</?body>|</?html>", qued("get", "cnt"), flags=re.I):
        if ":" in item:
            k, v = item.rsplit(":", 1)
            try:
                out[k.strip()] = float(v)
            except ValueError:
                pass
    return out

def set_polarizers(alpha, beta):
    """Polarizer 1 (Alice) -> pm1, Polarizer 2 (Bob) -> pm2. Angles in degrees."""
    qued("set", "pm1", f"{alpha:g}")
    qued("set", "pm2", f"{beta:g}")
    time.sleep(SETTLE_SECONDS)

def count_coincidences(seconds):
    """Set the integration window to `seconds`, discard the windows that may contain motor motion,
    then return the coincidence count of the next clean window."""
    global _int_ms
    ms = int(round(seconds * 1000))
    if ms != _int_ms:
        qued("set", "int", ms)
        _int_ms = ms
        time.sleep(0.3)
    target = read_counts()["Number of Measurements"] + DISCARD_WINDOWS + 1
    deadline = time.time() + seconds * (DISCARD_WINDOWS + 3) + 10
    while time.time() < deadline:
        c = read_counts()
        if c["Number of Measurements"] >= target:
            return int(c[COINCIDENCE_KEY])
        time.sleep(min(0.1, seconds / 10))
    raise TimeoutError("quED did not finish a new integration window in time")
# =============================================================================

def simulate(alpha, beta, seconds):
    th = math.radians(beta - alpha)
    if GROUND_TRUTH == "quantum":
        w = 0.5 * math.cos(th) ** 2
    else:
        f = th % math.pi
        f = math.pi - f if f > math.pi / 2 else f
        w = 0.5 - f / math.pi
    V = 0.85
    mean = 2400 * seconds * (V * w + (1 - V) / 4)
    return max(0, round(random.gauss(mean, math.sqrt(mean))))

HERE = Path(__file__).parent
# URL path -> html file (every page gets the hardware settings injected)
PAGES = {"/": "bell_fleet_tutorial.html", "/tutorial": "bell_fleet_tutorial.html",
         "/bell_fleet_tutorial.html": "bell_fleet_tutorial.html",
         "/game": "bell_fleet_game.html", "/bell_fleet_game.html": "bell_fleet_game.html"}
LOCK = threading.Lock()   # one measurement at a time

class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in PAGES:
            html = (HERE / PAGES[u.path]).read_text(encoding="utf-8")
            cfg = {"integrationSeconds": INTEGRATION_SECONDS,
                   "aliceBaseAngle": ALICE_BASE_ANGLE, "groundTruth": GROUND_TRUTH}
            html = html.replace("<!--HW_CONFIG-->",
                                "<script>window.__HW_CONFIG__=" + json.dumps(cfg) + "</script>")
            self._send(200, html, "text/html; charset=utf-8")
        elif re.fullmatch(r"/[\w.-]+\.(jpg|jpeg|png|gif|svg|webp)", u.path) and (HERE / u.path[1:]).is_file():
            data = (HERE / u.path[1:]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(u.path)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/measure":
            try:
                q = parse_qs(u.query)
                alpha, beta, seconds = (float(q[k][0]) for k in ("alpha", "beta", "seconds"))
                with LOCK:
                    set_polarizers(alpha, beta)
                    n = count_coincidences(seconds)
                    source = "hardware"
                    if n is None:
                        n, source = simulate(alpha, beta, seconds), "simulation"
                print(f"alpha={alpha:6.1f}  beta={beta:6.1f}  t={seconds}s  ->  {n}  ({source})")
                self._send(200, json.dumps({"coincidences": int(n), "source": source}), "application/json")
            except Exception as e:
                print("ERROR:", e)
                self._send(500, str(e), "text/plain")
        else:
            self._send(404, "not found", "text/plain")

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    try:
        c = read_counts()
        print(f"quED reachable at {QUED_IP}:{QUED_PORT}  (coincidences last window: {c.get(COINCIDENCE_KEY)})")
    except Exception as e:
        print(f"WARNING: cannot reach the quED at {QUED_IP}:{QUED_PORT} from {LOCAL_IP}: {e}\n         Measurements will fail until this is fixed.")
    print(f"Bell Fleet server: http://localhost:{PORT}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

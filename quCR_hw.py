"""
quCR hardware layer for server.py (standard library only).

  set_polarizers(alpha, beta)   -> moves motor 1 to alpha, motor 2 to beta (degrees)
  count_coincidences(seconds)   -> coincidence-01 counts over `seconds`, as int

Put this file next to server.py.
"""
import re, time, http.client
from urllib.parse import urlencode

# ============================ SETTINGS ============================
QUCR_IP   = "169.254.15.141"   # quCR address (quInfo > Info tab on the device)
SRC_IP    = "169.254.151.41"   # YOUR PC's Ethernet 2 address (ipconfig); forces the right adapter.
                               # Set to None if the quCR is on a normal router network.
PORT      = 8080
MOTOR_SETTLE_S = 3.0           # wait after a move; increase if the first reading after a big move is off
HTTP_TIMEOUT_S = 5
# ==================================================================

_last_angles = (None, None)
_int_ms_set = None


def _get(action, param, value=None):
    q = {"action": action, "param": param}
    if value is not None:
        q["value"] = value
    conn = http.client.HTTPConnection(
        QUCR_IP, PORT, timeout=HTTP_TIMEOUT_S,
        source_address=(SRC_IP, 0) if SRC_IP else None)
    try:
        conn.request("GET", "/?" + urlencode(q))
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", "replace")
        if resp.status != 200:
            raise RuntimeError(f"quCR HTTP {resp.status}: {body[:200]}")
        return body
    finally:
        conn.close()


def _read_counts():
    """Returns (measurement counter, coincidence-01 counts of last finished window)."""
    t = _get("get", "cnt")
    n = int(re.search(r"Number of Measurements:\s*(\d+)", t).group(1))
    c01 = int(re.search(r"(?:^|<br>)01:\s*(\d+)", t).group(1))
    return n, c01


def set_polarizers(alpha, beta):
    """Move polarizer 1 (motor 1) to alpha and polarizer 2 (motor 2) to beta, in degrees."""
    global _last_angles
    if (alpha, beta) == _last_angles:
        return
    _get("set", "pm1", alpha)
    _get("set", "pm2", beta)
    _last_angles = (alpha, beta)
    time.sleep(MOTOR_SETTLE_S)          # no position read-back exists, so we wait


def count_coincidences(seconds):
    """Coincidence-01 counts in one integration window of `seconds`."""
    global _int_ms_set
    int_ms = int(round(seconds * 1000))
    if int_ms != _int_ms_set:
        _get("set", "int", int_ms)
        _int_ms_set = int_ms
        time.sleep(seconds * 1.2)       # let the new window length take over

    n0, _ = _read_counts()
    deadline = time.time() + seconds * 4 + 5
    # The window in progress may include motor movement, so use the window that
    # finishes two counter ticks later (it started after the motors had settled).
    while time.time() < deadline:
        time.sleep(0.1)
        n, c = _read_counts()
        if n >= n0 + 2:
            return int(c)
    raise TimeoutError("quCR measurement counter did not advance (is the quCR counting?)")

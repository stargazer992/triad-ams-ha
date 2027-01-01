#!/usr/bin/env python3
"""Standalone snapshot / restore of the amp state (source, volume, mute, tone, loudness, 5-band EQ, mono, volume limits). Needs no Home Assistant, only Python 3.

    python3 triad_rollback.py snapshot <amp-ip> amp_snapshot.json      (read only)
    python3 triad_rollback.py restore  <amp-ip> amp_snapshot.json      (writes the amp)

Use it before the first switch to control mode, and any time Home Assistant is down and the
amp must be put back as Control4 left it.
"""
import json
import re
import socket
import sys

PORT = 52000
OUTPUTS = range(1, 25)


def tx(host, frame):
    s = socket.create_connection((host, PORT), timeout=3)
    s.sendall(bytes(frame))
    s.settimeout(1.5)
    try:
        return s.recv(200).decode("latin-1").strip("\x00").strip()
    except OSError:
        return ""
    finally:
        s.close()


def get(host, cmd, out):
    return tx(host, [0xFF, 0x55, 0x04, 0x03, cmd, 0xF5, out - 1])


TONE = {"bass": 0x2F, "treble": 0x30, "balance": 0x31}     # value = 0x18 + 2*dB (balance: + right, - left)


def parse_tone(kind, reply):
    """'Get Out[2] Bass : -3' -> -3.0; balance 'Bal Center' -> 0, 'Bal R 1' -> 1, 'Bal L 4' -> -4. None if not understood."""
    if not re.search(rf"Out\[\d+\]\s+{kind}", reply, re.IGNORECASE):
        return None
    if kind == "balance":
        b = re.search(r"Bal(?:ance)?\s*(Center|Centre|[LR])?\s*(-?\d+(?:\.\d+)?)?", reply.split(":", 1)[-1], re.IGNORECASE)
        if not b:
            return None
        side, num = b.group(1), b.group(2)
        if side and side.lower().startswith("c"):
            return 0.0
        if num is None:
            return None
        return -abs(float(num)) if side and side.upper() == "L" else abs(float(num)) if side else float(num)
    n = re.search(r":\s*(-?\d+(?:\.\d+)?)", reply)
    return float(n.group(1)) if n else None


def set_tone(host, out, kind, db):
    value = max(0, min(0x30, round(0x18 + 2 * max(-12.0, min(12.0, db)))))
    tx(host, [0xFF, 0x55, 0x04, 0x03, TONE[kind], out - 1, value])


def parse_loudness(reply):
    """'Get Out[2] Loudness status : On' -> True, '... : Off' -> False, None if not understood."""
    m = re.search(r"Loudness(?:\s+status)?\s*:?\s*(On|Off)\b", reply, re.IGNORECASE)
    return m.group(1).lower() == "on" if m else None


FREQS = ("20 Hz", "25 Hz", "31.5 Hz", "40 Hz", "50 Hz", "63 Hz", "80 Hz", "100 Hz", "125 Hz", "160 Hz", "200 Hz", "250 Hz",
         "315 Hz", "400 Hz", "500 Hz", "630 Hz", "800 Hz", "1 kHz", "1.25 kHz", "1.6 kHz", "2 kHz", "2.5 kHz", "3.15 kHz",
         "4 kHz", "5 kHz", "6.3 kHz", "8 kHz", "10 kHz", "12.5 kHz", "16 kHz", "20 kHz")
QS = ("0.5", "0.6", "0.7", "0.8", "0.9", "1", "2", "3")
LIMITS = {"max_volume_db": 0x1F, "turn_on_volume_db": 0x33}


def after_colon(reply, out):
    """The value in 'Get Out[2] Band 1 Gain : 3', or None if the amp answered something else."""
    m = re.search(rf"Get Out\[{out}\][^:]*:\s*(\S.*)", reply)
    return m.group(1).strip() if m else None


def number(text):
    m = re.match(r"-?\d+(?:\.\d+)?", text or "")
    return float(m.group(0)) if m else None


def read_extras(host, out):
    """5-band EQ, mono and volume limits (amps with v0.6.0 / v0.7.0 features)."""
    mono = after_colon(get(host, 0x10, out), out)
    return {
        "eq_gain": [number(after_colon(get(host, 0x25 + b, out), out)) for b in range(5)],
        "eq_freq": [after_colon(get(host, 0x20 + b, out), out) for b in range(5)],
        "eq_q": [number(after_colon(get(host, 0x2A + b, out), out)) for b in range(5)],
        "mono": mono.lower() == "mono" if mono else None,
        **{name: number(after_colon(get(host, cmd, out), out)) for name, cmd in LIMITS.items()},
    }


def restore_extras(host, out, saved):
    def put(cmd, value):
        tx(host, [0xFF, 0x55, 0x04, 0x03, cmd, out - 1, value])

    for b, gain in enumerate(saved.get("eq_gain") or []):
        if gain is not None:
            put(0x25 + b, max(0, min(0x30, round(0x18 + 2 * gain))))
    for b, freq in enumerate(saved.get("eq_freq") or []):
        if freq in FREQS:
            put(0x20 + b, FREQS.index(freq))
    for b, q in enumerate(saved.get("eq_q") or []):
        if q is not None and f"{q:g}" in QS:
            put(0x2A + b, QS.index(f"{q:g}"))
    if saved.get("mono") is not None:
        put(0x11 if saved["mono"] else 0x10, 1 if saved["mono"] else 0)
    if saved.get("turn_on_volume_db") is not None:
        put(LIMITS["turn_on_volume_db"], db_to_value(saved["turn_on_volume_db"]))


def snapshot(host, path):
    data = {}
    for out in OUTPUTS:
        src = get(host, 0x1D, out)
        vol = get(host, 0x1E, out)
        mute = get(host, 0x17, out)
        m = re.search(r"input (\d+)", src)
        v = re.search(r"Volume : (-?\d+(?:\.\d+)?)", vol)
        data[str(out)] = {
            "source": int(m.group(1)) if m else None,
            "volume_db": float(v.group(1)) if v else None,
            "muted": "mute" in mute.lower() and "unmute" not in mute.lower(),
            **{kind: parse_tone(kind, get(host, cmd, out)) for kind, cmd in TONE.items()},
            "loudness": parse_loudness(get(host, 0x1A, out)),
            **read_extras(host, out),
        }
    json.dump(data, open(path, "w"), indent=2)
    print(f"saved {len(data)} outputs to {path}")


# measured curve (value -> dB); kept in step with custom_components/triad_ams/protocol.py
POINTS = [
    (0, -108.5), (1, -100.3), (2, -92.7), (3, -85.8), (4, -79.5), (5, -73.9), (6, -69.0), (7, -64.6),
    (8, -61.0), (9, -58.0), (10, -55.6), (11, -53.9), (12, -52.0), (13, -50.5), (14, -49.6), (15, -48.7),
    (16, -47.7), (17, -46.8), (18, -45.9), (19, -45.0), (20, -44.1), (21, -43.2), (22, -42.3), (23, -41.4),
    (24, -40.6), (25, -39.7), (26, -38.9), (27, -38.0), (28, -37.2), (29, -36.4), (30, -35.6), (31, -34.8),
    (32, -34.0), (33, -33.2), (34, -32.4), (35, -31.7), (36, -30.9), (37, -30.2), (38, -29.4), (39, -28.7),
    (40, -28.0), (41, -27.2), (42, -26.5), (43, -25.8), (44, -25.1), (45, -24.5), (46, -23.8), (47, -23.1),
    (48, -22.5), (49, -21.8), (50, -21.2), (51, -20.5), (52, -19.9), (53, -19.3), (54, -18.7), (55, -18.1),
    (56, -17.5), (57, -16.9), (58, -16.4), (59, -15.8), (60, -15.3), (61, -14.7), (62, -14.2), (63, -13.7),
    (64, -13.1), (65, -12.6), (66, -12.1), (67, -11.6), (68, -11.1), (69, -10.7), (70, -10.2), (71, -9.7),
    (72, -9.3), (73, -8.9), (74, -8.4), (75, -8.0), (76, -7.6), (77, -7.2), (78, -6.8), (79, -6.4),
    (80, -6.0), (81, -5.6), (82, -5.3), (83, -4.9), (84, -4.6), (85, -4.2), (86, -3.9), (87, -3.6),
    (88, -3.3), (89, -3.0), (90, -2.7), (91, -2.4), (92, -2.1), (93, -1.8), (94, -1.6), (95, -1.3),
    (96, -1.1), (97, -0.9), (98, -0.6), (99, -0.4), (100, 0.0),
]


def db_to_value(db):
    if db <= POINTS[0][1]:
        return 0
    if db >= POINTS[-1][1]:
        return 100
    for (v0, d0), (v1, d1) in zip(POINTS, POINTS[1:]):
        if d0 <= db <= d1:
            return round(v0 + (v1 - v0) * (db - d0) / (d1 - d0))
    return 0


def set_volume(host, out, value):
    """Write a volume value; the amp's reply names the exact dB it landed on."""
    m = re.search(r"to (-?\d+(?:\.\d+)?)", tx(host, [0xFF, 0x55, 0x04, 0x03, 0x1E, out - 1, value]))
    return float(m.group(1)) if m else None


def seek_volume(host, out, target_db, steps=8):
    """The curve between measured points is only an estimate: step until the amp reports the saved dB."""
    value = db_to_value(target_db)
    db = set_volume(host, out, value)
    tried = {value}
    for _ in range(steps):
        if db is None or abs(db - target_db) <= 0.05:
            return
        value = max(0, min(100, value + (1 if db < target_db else -1)))
        if value in tried:
            return
        tried.add(value)
        db = set_volume(host, out, value)


def restore(host, path):
    data = json.load(open(path))
    for key, saved in data.items():
        out = int(key)
        if saved.get("max_volume_db") is not None:           # first: a lower limit could hold the volume down
            tx(host, [0xFF, 0x55, 0x04, 0x03, LIMITS["max_volume_db"], out - 1, db_to_value(saved["max_volume_db"])])
        if saved["volume_db"] is not None:
            seek_volume(host, out, saved["volume_db"])
        if saved["muted"]:
            tx(host, [0xFF, 0x55, 0x03, 0x03, 0x17, out - 1])
        src = 0x18 if saved["source"] is None else saved["source"] - 1
        tx(host, [0xFF, 0x55, 0x04, 0x03, 0x1D, out - 1, src])
        for kind in TONE:                                    # files from older versions have no tone: left as is
            if saved.get(kind) is not None:
                set_tone(host, out, kind, saved[kind])
        if saved.get("loudness") is not None:
            tx(host, [0xFF, 0x55, 0x04, 0x03, 0x1A if saved["loudness"] else 0x1B, out - 1, 1 if saved["loudness"] else 0])
        restore_extras(host, out, saved)
        print("restored output", out)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("snapshot", "restore"):
        sys.exit(__doc__)
    (snapshot if sys.argv[1] == "snapshot" else restore)(sys.argv[2], sys.argv[3])

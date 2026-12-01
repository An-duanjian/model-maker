"""Shared, deterministic math and validation for the offline FGO/Spine bridge."""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "fgo-spine-bridge/1"
PIXELS = 100.0


class BridgeError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BridgeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    def bad(value):
        raise BridgeError("Non-finite JSON number: " + value)
    return json.loads(Path(path).read_text("utf-8-sig"), parse_constant=bad)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, allow_nan=False,
                               separators=(",", ":")), "utf-8")


def number(value, label="number"):
    require(isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value), "Invalid " + label)
    return float(value)


def near(a, b, tolerance=1e-4):
    return abs(a - b) <= tolerance


def inside(root, relative):
    root = Path(root).resolve()
    result = (root / relative).resolve()
    require(result.is_relative_to(root), "Path escapes project: " + str(relative))
    return result


def identity():
    return [[float(i == j) for j in range(4)] for i in range(4)]


def mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def point(a, p):
    return [sum(a[i][j] * p[j] for j in range(3)) + a[i][3] for i in range(3)]


def inverse(a):
    x = [list(row) + list(identity()[i]) for i, row in enumerate(a)]
    for i in range(4):
        pivot = max(range(i, 4), key=lambda j: abs(x[j][i]))
        require(abs(x[pivot][i]) > 1e-12, "Singular transform")
        x[i], x[pivot] = x[pivot], x[i]
        s = x[i][i]
        x[i] = [v / s for v in x[i]]
        for j in range(4):
            if i != j:
                s = x[j][i]
                x[j] = [v - s * w for v, w in zip(x[j], x[i])]
    return [r[4:] for r in x]


def matrix(position, quaternion, scale):
    x, y, z, w = quaternion
    n = x*x + y*y + z*z + w*w
    require(n > 1e-12, "Zero quaternion")
    k = 2 / n
    r = [[1-k*(y*y+z*z), k*(x*y-z*w), k*(x*z+y*w)],
         [k*(x*y+z*w), 1-k*(x*x+z*z), k*(y*z-x*w)],
         [k*(x*z-y*w), k*(y*z+x*w), 1-k*(x*x+y*y)]]
    return [[r[i][j] * scale[j] for j in range(3)] + [position[i]] for i in range(3)] + [[0, 0, 0, 1]]


def q_euler(v):
    # Unity ZXY: qY * qX * qZ, in Unity coordinates.
    x, y, z = [math.radians(t) / 2 for t in v]
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return [cy*sx*cz+sy*cx*sz, sy*cx*cz-cy*sx*sz, cy*cx*sz-sy*sx*cz, cy*cx*cz+sy*sx*sz]


def rx_angle(q):
    return math.degrees(2 * math.atan2(q[0], q[3]))


def project_rotation_scale(q, scale):
    """Orthographic YZ submatrix; source depth coupling is intentionally retained only in Unity."""
    m = matrix([0, 0, 0], q, scale)
    a, b, c, d = m[2][2], -m[2][1], -m[1][2], m[1][1]
    sx, sy = math.hypot(a, c), math.hypot(b, d)
    angle = math.degrees(math.atan2(c, a)) if sx > 1e-10 else 0
    shear = math.degrees(math.atan2(d, b))-angle-90 if sy > 1e-10 else 0
    shear = (shear+180) % 360-180
    return angle, sx, sy, shear


def curve_value(channel, time):
    storage = channel["storage"]
    if storage == "constant":
        return channel["value"]
    if storage == "dense":
        values = channel["values"]
        frame = max(0, min(len(values)-1, (time-channel["beginTime"])*channel["sampleRate"]))
        i = int(frame)
        return values[i] + (values[min(i+1, len(values)-1)] - values[i])*(frame-i)
    keys = channel["keys"]
    i = max(0, bisect.bisect_right([k["time"] for k in keys], time + 1e-7)-1)
    key = keys[i]
    if abs(key["time"]) > 1e20:
        return key["value"]
    d = max(0, time-key["time"])
    a, b, c, v = key["polynomial"]
    return ((a*d+b)*d+c)*d+v


def sample_times(end, fps=30):
    times = [i/fps for i in range(int(math.floor(end*fps+1e-5))+1)]
    if abs(times[-1]-end) < 1e-5:
        times[-1] = end
    else:
        times.append(end)
    return times


def connected_parts(vertex_count, triangles):
    parents = list(range(vertex_count))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    for a, b, c in triangles:
        for j in (b, c):
            x, y = root(a), root(j)
            if x != y:
                parents[x] = y
    groups = {}
    for i in range(vertex_count):
        groups.setdefault(root(i), []).append(i)
    return sorted(groups.values(), key=min)


def hull_order(ids, positions):
    # Mesh hull must lead the vertex array. All source indices remain in mapping.
    pts = sorted(set((-positions[i][2], positions[i][1], i) for i in ids))
    def cross(o, a, b):
        return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 1e-12:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 1e-12:
            hi.pop()
        hi.append(p)
    hull = list(dict.fromkeys(p[2] for p in lo[:-1]+hi[:-1]))
    return hull + [i for i in ids if i not in set(hull)], len(hull)


def skins(document):
    result = {}
    value = document.get("skins", [])
    require(isinstance(value, list), "Expected Spine 4.x skins list")
    for skin in value:
        require(skin["name"] not in result, "Duplicate skin")
        result[skin["name"]] = skin.get("attachments", {})
    return result


def timeline_value(keys, time, field, default):
    if not keys or time < keys[0].get("time", 0)-1e-7:
        return default
    ts = [k.get("time", 0) for k in keys]
    i = min(len(keys)-1, max(0, bisect.bisect_right(ts, time+1e-7)-1))
    k = keys[i]
    value = number(k.get(field, default))
    if i+1 == len(keys) or k.get("curve") == "stepped":
        return value
    t1, t2 = ts[i], ts[i+1]
    nxt = number(keys[i+1].get(field, default))
    curve = k.get("curve")
    if curve is None:
        return value+(nxt-value)*((time-t1)/(t2-t1))
    require(isinstance(curve, list) and len(curve) in (4, 8), "Unsupported Spine curve")
    # Spine 4.x stores absolute time/value Bezier control points per channel.
    offset = 4 if len(curve) == 8 and field == "y" else 0
    x1, y1, x2, y2 = curve[offset:offset+4]
    low, high = 0.0, 1.0
    for _ in range(32):
        u = (low+high)/2
        x = (1-u)**3*t1+3*(1-u)**2*u*x1+3*(1-u)*u*u*x2+u**3*t2
        if x < time:
            low = u
        else:
            high = u
    u = (low+high)/2
    return (1-u)**3*value+3*(1-u)**2*u*y1+3*(1-u)*u*u*y2+u**3*nxt

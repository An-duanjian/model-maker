"""Apply planar timeline deltas without resampling untouched Unity channels."""
from __future__ import annotations

import bisect
import math
import struct

from .common import require, near, number, timeline_value


def validate_keys(keys, kind, duration):
    require(isinstance(keys, list) and keys, "Empty/invalid animation timeline")
    previous = -1.0
    for key in keys:
        allowed = {"time", "curve", "value"} if kind in ("rotate", "translatex", "translatey", "scalex", "scaley") else {"time", "curve", "x", "y"}
        require(not (set(key)-allowed), "Unsupported animation key fields")
        t = number(key.get("time", 0))
        require(t >= 0 and t <= duration+1e-4 and t > previous, "Invalid/reordered key time or changed clip duration")
        previous = t
        for field in set(key)-{"time", "curve"}:
            number(key[field])
        require(key.get("curve") in (None, "stepped") or isinstance(key.get("curve"), list), "Invalid curve")


def timeline_channel(tracks, kind, field):
    suffix = {"x": "x", "y": "y"}.get(field)
    separate = kind+suffix if suffix else ""
    require(not (kind in tracks and separate in tracks), "Combined and split timelines conflict")
    if separate in tracks:
        return tracks[separate], "value"
    return tracks.get(kind, []), field


def changes_for_clip(baseline, edited, mapping, tolerance=1e-4):
    duration = mapping["duration"]
    allowed_kinds = {"rotate", "translate", "translatex", "translatey", "scale", "scalex", "scaley", "shear"}
    require(not (set(edited)-{"bones"}), "Unsupported animation tracks (deform, draw order, events, constraints, etc.)")
    base = baseline.get("bones", {})
    after = edited.get("bones", {})
    require(set(after).issubset(base), "Animation targets an unknown/unmapped bone")
    for name, tracks in after.items():
        require(not (set(tracks)-allowed_kinds), "Unsupported bone timeline on " + name)
        for kind, keys in tracks.items():
            validate_keys(keys, kind, duration)
            if kind == "shear":
                old = base.get(name, {}).get(kind, [])
                probe = sorted(set([0.0, duration]+[k.get("time", 0) for k in keys+old]))
                probe += [(a+b)/2 for a, b in zip(probe, probe[1:])]
                require(all(abs(timeline_value(keys, t, f, 0)-timeline_value(old, t, f, 0)) <= tolerance
                            for t in probe for f in ("x", "y")), "Projected shear is preview-only")
        mapped_kinds = {k.split("/")[1] for k in mapping["channels"] if k.startswith(name+"/")}
        for kind in tracks:
            require(kind == "shear" or kind.rstrip("xy") in mapped_kinds, "New animation property has no source binding")
    for name, tracks in base.items():
        if "shear" in tracks and "shear" not in after.get(name, {}):
            old = tracks["shear"]
            require(all(abs(timeline_value(old, k.get("time", 0), f, 0)) <= tolerance
                        for k in old for f in ("x", "y")), "Projected shear timeline removed")
    result = []
    for token, channel in mapping["channels"].items():
        name, kind, field = token.split("/")
        bk, bf = timeline_channel(base.get(name, {}), kind, field)
        ek, ef = timeline_channel(after.get(name, {}), kind, field)
        if bk == ek and bf == ef:
            continue
        default = 1 if kind == "scale" else 0
        times = sorted(set([0.0, duration]+[float(k.get("time", 0)) for k in bk+ek]))
        probes = sorted(set(times+[(a+b)/2 for a, b in zip(times, times[1:])]))
        delta = lambda t, bk=bk, ek=ek, bf=bf, ef=ef, d=default: timeline_value(ek, t, ef, d)-timeline_value(bk, t, bf, d)
        if all(abs(delta(t)) <= tolerance for t in probes):
            continue
        require(channel["editable"], "Locked animation channel " + token + ": " + str(channel["lockedReason"]))
        # A constant offset is exact regardless of the source's stepped keys.
        same_keys = len(bk) == len(ek) and all(
            number(b.get("time", 0)) == number(e.get("time", 0)) and
            b.get("curve") == e.get("curve") for b, e in zip(bk, ek))
        key_deltas = [number(e.get(ef, default))-number(b.get(bf, default))
                      for b, e in zip(bk, ek)] if same_keys else []
        constant_delta = bool(key_deltas) and max(key_deltas)-min(key_deltas) <= tolerance
        require(all(k.get("curve") is None for k in bk+ek) or constant_delta,
                "Edited curve must be linear for exact writeback: " + token)
        factor = channel["factor"]
        result.append({"token": token, "scalar": channel["scalar"], "storage": channel["storage"],
                       "times": times, "delta": lambda t, fn=delta, f=factor: fn(t)/f})
    return result


def parse_stream(stream):
    raw = struct.pack("<%dI" % len(stream["data"]), *stream["data"])
    frames = {}
    at = 0
    while at < len(raw):
        time, count = struct.unpack_from("<fi", raw, at)
        at += 8
        require(time not in frames, "Duplicate streamed frame time")
        records = {}
        for _ in range(count):
            idx = struct.unpack_from("<i", raw, at)[0]
            require(idx not in records, "Duplicate streamed scalar")
            records[idx] = raw[at:at+20]
            at += 20
        frames[time] = records
    require(at == len(raw), "Malformed source animation stream")
    return frames


def add_curve_deltas(tree, changes, start, duration):
    data = tree["m_MuscleClip"]["m_Clip"]["data"]
    streamed, dense, constant = data["m_StreamedClip"], data["m_DenseClip"], data["m_ConstantClip"]["data"]
    ns, nd = streamed["curveCount"], dense["m_CurveCount"]
    frames = parse_stream(streamed)
    stream_changed = False
    applied = []
    for change in changes:
        scalar, delta = change["scalar"], change["delta"]
        if scalar < ns:
            original = sorted((t, struct.unpack("<i4f", records[scalar])[1:])
                              for t, records in frames.items() if scalar in records)
            require(original, "Missing source stream scalar")
            ots = [t for t, _ in original]
            key_times = sorted(set([t for t, _ in original]+[start+t for t in change["times"]]))
            for records in frames.values():
                records.pop(scalar, None)
            for time in key_times:
                i = max(0, bisect.bisect_right(ots, time+1e-7)-1)
                origin, polynomial = original[i]
                a, b, c, v = polynomial
                if abs(time) > 1e20:
                    offset = delta(0 if time < 0 else duration)
                    a2, b2, c2, v2 = a, b, c, v+offset
                else:
                    d = max(0, time-origin) if abs(origin) < 1e20 else 0
                    v2 = ((a*d+b)*d+c)*d+v
                    a2, b2, c2 = a, b+3*a*d, c+2*b*d+3*a*d*d
                    local = max(0, min(duration, time-start))
                    offset = delta(local)
                    future = next((t for t in change["times"] if t > local+1e-7), None)
                    slope = 0 if future is None else (delta(future)-offset)/(future-local)
                    v2 += offset
                    c2 += slope
                ft = struct.unpack("<f", struct.pack("<f", time))[0]
                require(all(math.isfinite(x) for x in (a2, b2, c2, v2)), "Non-finite animation coefficients")
                frames.setdefault(ft, {})[scalar] = struct.pack("<i4f", scalar, a2, b2, c2, v2)
            stream_changed = True
        elif scalar < ns+nd:
            # A dense scalar can only retain its representation for deltas linear
            # on the original dense grid. Off-grid slope changes would be lossy.
            rate, begin = dense["m_SampleRate"], dense["m_BeginTime"]
            for t in change["times"]:
                frame = (t+start-begin)*rate
                if 1e-5 < t < duration-1e-5:
                    left = max(0, t-1e-4)
                    right = min(duration, t+1e-4)
                    sl = (delta(t)-delta(left))/(t-left)
                    sr = (delta(right)-delta(t))/(right-t)
                    require(abs(sl-sr) < 1e-3 or abs(frame-round(frame)) < 1e-4,
                            "Dense curve edit has an off-grid corner; exact writeback is unavailable")
            ci = scalar-ns
            for frame in range(dense["m_FrameCount"]):
                at = frame*nd+ci
                time = max(0, min(duration, begin+frame/rate-start))
                dense["m_SampleArray"][at] += delta(time)
        else:
            offsets = [delta(t) for t in change["times"]]
            require(max(offsets)-min(offsets) < 1e-6,
                    "Cannot animate a constant source scalar without reorganizing Unity curve storage")
            constant[scalar-ns-nd] += offsets[0]
        applied.append({k: v for k, v in change.items() if k != "delta"})
    if stream_changed:
        packed = bytearray()
        for time, records in sorted(frames.items()):
            # Source frames include the optional empty +infinity terminator.
            packed.extend(struct.pack("<fi", time, len(records)))
            for idx, record in sorted(records.items()):
                packed.extend(record)
        tree["m_MuscleClipSize"] += len(packed) - 4 * len(streamed["data"])
        streamed["data"] = list(struct.unpack("<%dI" % (len(packed)//4), packed))
    return applied

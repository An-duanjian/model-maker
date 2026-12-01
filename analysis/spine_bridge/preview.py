"""Continuous decomposition of projected 3D transforms for Spine previews.

Angles are equivalent modulo a turn; flipping a column's scale and adding half
a turn is equivalent too. Interpolating arbitrary atan2 branches introduces
motion that is absent from the source matrix, especially on mirrored armor.
"""
from __future__ import annotations

import math
import copy

from .common import matrix, q_euler, curve_value, sample_times, timeline_value, project_rotation_scale


def editor_setup_projection(quaternion, scale):
    """Use a finite reference for relative scale when a 3D axis projects to zero.

    Spine clamps near-zero setup scales on import. An epsilon above that clamp
    keeps animation ratios finite; projected keys still reproduce the source
    matrices, including collapsed axes. Only the editor setup pose is regularized.
    """
    angle, sx, sy, shear = project_rotation_scale(quaternion, scale)
    return angle, max(sx, 1e-4), max(sy, 1e-4), shear


def pose_matrix(pose):
    angle, sx, sy, shear = pose
    x, y = math.radians(angle), math.radians(angle+90+shear)
    return math.cos(x)*sx, math.cos(y)*sy, math.sin(x)*sx, math.sin(y)*sy


def continuous_projection(quaternion, scale, previous):
    m = matrix([0, 0, 0], quaternion, scale)
    columns = ((m[2][2], -m[1][2]), (-m[2][1], m[1][1]))
    old_angles = (previous[0], previous[0]+90+previous[3])
    axes = []
    for (x, y), old in zip(columns, old_angles):
        length = math.hypot(x, y)
        angle = math.degrees(math.atan2(y, x)) if length > 1e-10 else old
        turns = round((old-angle)/180)
        axes.append((angle+180*turns, -length if turns % 2 else length))
    (angle, sx), (y_angle, sy) = axes
    return angle, sx, sy, y_angle-angle-90


def projected_keys(original, bone, rotation_binding, scale_binding, start, duration, fps):
    """Refine only projected channels; retain every original sampling time.

    Probe quarter points as well as midpoints: an S curve or angle branch can
    agree at the midpoint yet differ badly elsewhere. Tolerance bounds local
    matrix coefficients at the probes, not full world-space rendering error.
    """
    def source(time):
        if rotation_binding:
            values = [curve_value(c, time+start) for c in rotation_binding["channels"]]
            q = values if rotation_binding["property"] == "m_LocalRotation" else q_euler(values)
        else:
            q = [original["rotation"][k] for k in "xyzw"]
        scale = ([curve_value(c, time+start) for c in scale_binding["channels"]]
                 if scale_binding else [original["scale"][k] for k in "xyz"])
        return q, scale

    setup = (bone["rotation"], bone["scaleX"], bone["scaleY"], bone.get("shearY", 0))
    first = continuous_projection(*source(0), setup)
    poses = [(0.0, first)]
    stats = {"refinedIntervals": 0, "refinementLimitHits": 0,
             "maxAcceptedMatrixError": 0.0, "halfTurnBranches": 0}

    def interval(t0, p0, t1, depth=0):
        values, previous = [], p0
        for fraction in (0.25, 0.5, 0.75, 1.0):
            t = t0+(t1-t0)*fraction
            previous = continuous_projection(*source(t), previous)
            values.append(previous)
        end = values[-1]
        errors = []
        for fraction, actual in zip((0.25, 0.5, 0.75), values):
            linear = tuple(a+(b-a)*fraction for a, b in zip(p0, end))
            target, estimate = pose_matrix(actual), pose_matrix(linear)
            error = max(abs(a-b) for a, b in zip(target, estimate))
            limit = 2e-4+1e-4*max(abs(x) for x in target)
            errors.append((error, limit))
        refine = any(error > limit for error, limit in errors)
        if refine and depth < 7:
            stats["refinedIntervals"] += 1
            middle = (t0+t1)/2
            interval(t0, p0, middle, depth+1)
            interval(middle, poses[-1][1], t1, depth+1)
        else:
            if refine:
                stats["refinementLimitHits"] += 1
            stats["maxAcceptedMatrixError"] = max(stats["maxAcceptedMatrixError"], *(e for e, _ in errors))
            stats["halfTurnBranches"] += int(end[1] < 0 or end[2] < 0)
            poses.append((t1, end))

    for time in sample_times(duration, fps)[1:]:
        interval(poses[-1][0], poses[-1][1], time)
    # The 4.3.23 editor snaps keys less than ~0.01 frame from an integer frame.
    # Keep the exact original frame sample instead of importing a nearby key
    # whose time the editor silently moves. Do not loosen baseline time checks.
    stable = [(t, p) for t, p in poses if abs(t-duration) < 1e-9
              or abs(t*fps-round(t*fps)) < 1e-6
              or abs(t*fps-round(t*fps)) >= 0.01001]
    stats["editorSnapGuardSamplesRemoved"] = len(poses)-len(stable)
    poses = stable
    rotate, scale, shear = [], [], []
    for time, (angle, sx, sy, sh) in poses:
        rotate.append({"time": time, "value": angle-bone["rotation"]})
        scale.append({"time": time, "x": sx/bone["scaleX"] if bone["scaleX"] else 0,
                      "y": sy/bone["scaleY"] if bone["scaleY"] else 0})
        shear.append({"time": time, "x": 0, "y": sh-bone.get("shearY", 0)})
    stats["sampleCount"] = len(poses)
    return rotate, scale, shear, stats


def hold_parking_transitions(tracks, bones, duration, fps):
    """Keep a collapsed variant's parking transition discrete in the preview.

    A >=1000 pixel local jump with a collapsed ancestor at an endpoint is a
    parking candidate, not ordinary motion. Hold just that subtree's transform
    channels over that one source-frame interval. Integer poses and source
    Unity curves remain intact. Never convert the whole animation to stepped.
    """
    by_name = {b["name"]: b for b in bones}
    intervals = set()
    times = sample_times(duration, fps)
    for name, timelines in tracks.items():
        keys = timelines.get("translate", [])
        if not keys:
            continue
        for left, right in zip(times, times[1:]):
            distance = math.hypot(*(timeline_value(keys, right, f, 0)-timeline_value(keys, left, f, 0)
                                    for f in ("x", "y")))
            if distance < 1000:
                continue
            ancestor = name
            while ancestor:
                b = by_name[ancestor]
                scale = tracks.get(ancestor, {}).get("scale", [])
                collapsed = any(max(abs(b.get("scaleX" if f == "x" else "scaleY", 1)
                                        * timeline_value(scale, t, f, 1)) for f in ("x", "y")) <= 0.011
                                for t in (left, right))
                if collapsed:
                    intervals.add((left, right, ancestor))
                    break
                ancestor = b.get("parent")

    def descendant(name, ancestor):
        while name:
            if name == ancestor:
                return True
            name = by_name[name].get("parent")
        return False

    report = []
    # Evaluate all boundary poses from the original timelines before applying holds.
    original = copy.deepcopy(tracks) if intervals else tracks
    for left, right, ancestor in sorted(intervals):
        affected = []
        for name, timelines in tracks.items():
            if not descendant(name, ancestor):
                continue
            for kind, keys in list(timelines.items()):
                source = original[name][kind]
                fields = ("value",) if kind == "rotate" else ("x", "y")
                default = 1 if kind == "scale" else 0
                a = {"time": left, "curve": "stepped"}
                b = {"time": right}
                for f in fields:
                    a[f] = timeline_value(source, left, f, default)
                    b[f] = timeline_value(source, right, f, default)
                # Keep the next segment's curve, including a preceding hold.
                existing = next((k for k in keys if abs(k.get("time", 0)-right) < 1e-9), None)
                if existing and "curve" in existing:
                    b["curve"] = existing["curve"]
                # End the discrete transition 1/64 source frame early, followed
                # by a constant landing segment. This avoids editor float-time
                # rounding delaying some subtrees past an integer playback tick.
                # The lead is beyond the editor's ~0.01 frame key snap radius.
                landing = dict(b, time=right-(right-left)/64, curve="stepped")
                timelines[kind] = sorted([k for k in keys if k.get("time", 0) < left-1e-9
                                         or k.get("time", 0) > right+1e-9]+[a, landing, b], key=lambda k: k["time"])
            affected.append(name)
        report.append({"start": left, "end": right, "root": ancestor, "bones": affected,
                       "landingTime": right-(right-left)/64,
                       "reason": "Collapsed variant and >=1000 pixel parking travel; preview only"})
    return report

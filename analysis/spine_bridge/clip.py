"""Decode Unity muscle-clip channels without a servant-specific export cache."""
from __future__ import annotations

import math
import struct

from .common import require


def decode_clip(tree, hashes):
    muscle = tree["m_MuscleClip"]
    data = muscle["m_Clip"]["data"]
    stream, dense = data["m_StreamedClip"], data["m_DenseClip"]
    constant = data["m_ConstantClip"]["data"]
    stream_count = stream["curveCount"]
    require(0 <= stream_count <= 1_000_000, "Invalid streamed curve count")
    channels = [[] for _ in range(stream_count)]
    raw = struct.pack("<%dI" % len(stream["data"]), *stream["data"])
    offset = 0
    while offset < len(raw):
        require(offset+8 <= len(raw), "Truncated streamed animation frame")
        time, count = struct.unpack_from("<fi", raw, offset)
        offset += 8
        end_marker = time == math.inf and count == 0 and offset == len(raw)
        require((math.isfinite(time) or end_marker) and 0 <= count <= stream_count,
                "Invalid streamed animation frame")
        require(offset+20*count <= len(raw), "Truncated streamed animation scalars")
        seen = set()
        for _ in range(count):
            index, a, b, c, value = struct.unpack_from("<i4f", raw, offset)
            offset += 20
            require(0 <= index < stream_count and index not in seen,
                    "Invalid/duplicate streamed animation scalar")
            require(all(math.isfinite(v) for v in (a, b, c, value)),
                    "Non-finite animation coefficient")
            seen.add(index)
            channels[index].append({"time": time, "value": value,
                                    "polynomial": [a, b, c, value]})
    dense_count = dense["m_CurveCount"]
    frames = dense["m_FrameCount"]
    require(dense_count >= 0 and frames >= 0 and len(dense["m_SampleArray"]) == dense_count*frames,
            "Dense animation sample count mismatch")
    if dense_count:
        require(dense["m_SampleRate"] > 0, "Invalid dense animation sample rate")
    scalars = [{"storage": "streamed", "keys": keys} for keys in channels]
    for index in range(dense_count):
        scalars.append({"storage": "dense", "beginTime": dense["m_BeginTime"],
                        "sampleRate": dense["m_SampleRate"],
                        "values": dense["m_SampleArray"][index::dense_count]})
    scalars.extend({"storage": "constant", "value": value} for value in constant)
    bindings = []
    offset = 0
    names = {1: "m_LocalPosition", 2: "m_LocalRotation", 3: "m_LocalScale", 4: "localEulerAnglesRaw"}
    for binding in tree["m_ClipBindingConstant"]["genericBindings"]:
        attribute = binding["attribute"]
        transform = binding["typeID"] == 4
        dimension = {1: 3, 2: 4, 3: 3, 4: 3}.get(attribute, 1) if transform else 1
        require(offset+dimension <= len(scalars), "Animation binding exceeds available scalars")
        paths = sorted(hashes.get(binding["path"], set()))
        bindings.append({"binding": binding, "paths": paths,
                         "property": names.get(attribute, "unknown") if transform else "non-transform",
                         "scalarOffset": offset,
                         "channels": [dict(axis="xyzw"[i] if dimension > 1 else "value", **channel)
                                      for i, channel in enumerate(scalars[offset:offset+dimension])]})
        offset += dimension
    require(offset == len(scalars), "Animation scalar/binding count mismatch: "+tree["m_Name"])
    return {"name": tree["m_Name"], "sampleRate": tree["m_SampleRate"],
            "start": muscle["m_StartTime"], "end": muscle["m_StopTime"],
            "legacy": tree["m_Legacy"], "loop": muscle.get("m_LoopTime"),
            "scalarCounts": {"streamed": stream_count, "dense": dense_count, "constant": len(constant)},
            "bindingCount": len(bindings), "resolvedBindings": sum(bool(b["paths"]) for b in bindings),
            "bindings": bindings}

"""Generate a versioned editable Spine project beside immutable Unity sources."""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
import re
from pathlib import Path

from .common import (ROOT, FORMAT, PIXELS, require, sha, write_json, read_json,
                     connected_parts, curve_value, sample_times,
                     rx_angle, point, q_euler)
from .mesh import mesh_previews
from .preview import projected_keys, hold_parking_transitions, editor_setup_projection

sys.path.insert(0, str(ROOT / "analysis/unity-deps"))
sys.path.insert(0, str(ROOT / "analysis/scripts"))
import UnityPy


def reduce_linear_keys(keys, tolerance=0.0001):
    """Remove redundant sampled keys while bounding error at all source samples."""
    if len(keys) < 3:
        return keys
    fields = sorted(set(keys[0])-{"time"})
    keep = {0, len(keys)-1}
    stack = [(0, len(keys)-1)]
    while stack:
        start, end = stack.pop()
        span = keys[end]["time"]-keys[start]["time"]
        worst, at = tolerance, None
        for i in range(start+1, end):
            u = (keys[i]["time"]-keys[start]["time"])/span
            error = max(abs(keys[i][f]-(keys[start][f]+u*(keys[end][f]-keys[start][f]))) for f in fields)
            if error > worst:
                worst, at = error, i
        if at is not None:
            keep.add(at)
            stack.extend([(start, at), (at, end)])
    return [keys[i] for i in sorted(keep)]


def export_project(destination, model=None, spine_version="4.3.23", fps=30, source=None, root=None):
    require(spine_version.startswith(("4.2.", "4.3.")), "Supported JSON profiles: Spine 4.2 or 4.3")
    require(1 <= fps <= 120, "Invalid sampling fps")
    dest = Path(destination).resolve()
    require(not dest.exists(), "Project destination already exists")
    if source is None:
        model = str(model or "800190")
        options = [ROOT/"FGOAssetToolBox/data/Bilibili/Download/Asset/Servants"/model,
                   ROOT/"analysis/paladin-mash/decrypted"/("Servants__"+model+".bundle")]
        source = next((p for p in options if p.is_file()), None)
        require(source is not None, "Model not found locally; specify --source with a UnityFS bundle path")
    else:
        source_path = Path(source)
        named_bundle = source_path.stem.lower() in {"model", "asset", "bundle", "character"}
        model = str(model or (source_path.parent.name if named_bundle else source_path.stem))
    from .source import extract_source
    data = extract_source(source, root)
    raw, env, objects = data["raw"], data["env"], data["objects"]
    geometry, nodes = data["geometry"], data["nodes"]
    nodes.sort(key=lambda x: (x["path"].count("/"), x["path"]))
    by_id = {x["pathID"]: x for x in nodes}
    index = {x["pathID"]: i for i, x in enumerate(nodes)}
    path_index = {x["relativePath"]: i for i, x in enumerate(nodes)}
    bones, bone_map = [], []
    for i, node in enumerate(nodes):
        q = [node["rotation"][k] for k in "xyzw"]
        name = "b%04d_%s" % (i, re.sub(r"[^\w.-]", "_", node["name"]))
        b = {"name": name, "x": -node["position"]["z"]*PIXELS,
             "y": node["position"]["y"]*PIXELS, "rotation": rx_angle(q),
             "scaleX": node["scale"]["z"], "scaleY": node["scale"]["y"]}
        if abs(q[1])+abs(q[2]) >= 1e-5:
            angle, sx, sy, shear = editor_setup_projection(q, [node["scale"][k] for k in "xyz"])
            b.update(rotation=angle, scaleX=sx, scaleY=sy, shearY=shear)
        if node["parent"] in index:
            b["parent"] = bones[index[node["parent"]]]["name"]
        bones.append(b)
        bone_map.append(dict(node, spineName=name, spineIndex=i,
                             setupPlanar=abs(q[1])+abs(q[2]) < 1e-5))
    textures = data["textures"]
    primary_texture = next(iter(textures.values()))
    mapping = {"format": FORMAT, "model": model, "pixelsPerUnit": PIXELS,
               "spineVersion": spine_version, "samplingFps": fps,
               "bones": bone_map, "attachments": {}, "meshes": {}, "animations": {},
               "texture": primary_texture, "textures": textures, "sourceRoot": data["root"],
               "adapter": "unity-character/2"}
    slots, attachments, ordering = [], {}, []
    for geo in geometry:
        mid = geo["pathID"]
        require(objects[int(mid)].read_typetree()["m_VertexData"]["m_VertexCount"] == len(geo["positions"]),
                "Source geometry does not match export")
        bone_ids = geo["boneTransformIDs"]
        mapping["meshes"].setdefault(mid, {"name": geo["name"], "positions": geo["positions"],
                "boneIndices": geo["boneIndices"], "boneWeights": geo["boneWeights"],
                "bindPoses": geo["bindPoses"], "boneTransformIDs": bone_ids})
        previews = []
        for si, submesh in enumerate(geo["submeshes"]):
            triangles = submesh["triangles"]
            parts = connected_parts(len(geo["positions"]), triangles)
            vertex_part = {v: n for n, ids in enumerate(parts) for v in ids}
            part_triangles = [[] for _ in parts]
            for triangle in triangles:
                part_triangles[vertex_part[triangle[0]]].append(triangle)
            for n, ids in enumerate(parts):
                if part_triangles[n]:
                    previews.extend((si, n, preview, submesh) for preview in mesh_previews(
                        ids, part_triangles[n], submesh["uv"], submesh.get("textureWrap")))
        for si, n, preview, submesh in previews:
            ids = preview["vertexIDs"]
            name = geo["previewName"] + "__s%02d_p%03d" % (si, n) + preview["suffix"]
            texture = textures[submesh["textureID"]]
            vertices = []
            for vi in ids:
                refs = []
                for slot, weight in enumerate(geo["boneWeights"][vi]):
                    if weight <= 1e-8:
                        continue
                    bi = geo["boneIndices"][vi][slot]
                    bp = geo["bindPoses"][bi]
                    m = [[bp["e%d%d" % (r, c)] for c in range(4)] for r in range(4)]
                    bind = point(m, geo["positions"][vi])
                    refs.append((index[bone_ids[bi]], -bind[2]*PIXELS, bind[1]*PIXELS, weight))
                require(refs, "Vertex has no skin weights")
                # Inconsistent per-vertex influence order makes the editor's
                # inferred bone ordering cyclic, even though runtimes accept it.
                refs.sort(key=lambda r: r[0])
                vertices.append(len(refs))
                for ref in refs:
                    vertices.extend(ref)
            a = {"type": "mesh", "path": texture["image"], "uvs": preview["uvs"],
                 "triangles": preview["triangles"], "edges": preview["edges"],
                 "vertices": vertices, "hull": preview["hull"], "width": texture["width"], "height": texture["height"]}
            attachments[name] = {name: a}
            depth = sum(geo["positions"][v][0] for v in ids)/len(ids)
            ordering.append((depth, name))
            editable = all(max(abs(geo["bindPoses"][geo["boneIndices"][vi][j]][key])
                               for key in ("e10", "e20", "e01", "e02")) < 1e-5
                           for vi in ids for j, w in enumerate(geo["boneWeights"][vi]) if w > 1e-8)
            mapping["attachments"][name] = {"meshID": mid, "vertexIDs": ids,
                    "rendererID": geo["rendererID"], "boneTransformIDs": bone_ids,
                    "textureID": submesh["textureID"], "materialID": submesh["materialID"],
                    "editableVertices": editable and not preview["previewSplit"], "depth": depth,
                    "previewSplit": preview["previewSplit"], "previewUvAdjusted": preview["previewUvAdjusted"],
                    "previewUvTileOffset": preview["previewUvTileOffset"],
                    "note": "Projected 3D part; source retained" if not editable or preview["previewSplit"] else "Planar bind mapping"}
    for _, name in sorted(ordering, key=lambda p: (-p[0], p[1])):
        slots.append({"name": name, "bone": bones[0]["name"], "attachment": name})
    animations, preview_report, parking_report = {}, {}, {}
    for clip in data["clips"]:
        duration = clip["end"]-clip["start"]
        times = sample_times(duration, fps)
        tracks, channels, nonplanar, quaternion_bones = {}, {}, set(), set()
        for i, b in enumerate(bone_map):
            if not b["setupPlanar"]:
                nonplanar.add(i)
        for binding in clip["bindings"]:
            matches = [p for p in binding["paths"] if p in path_index]
            require(len(matches) == 1, "Animation binding path is ambiguous")
            idx = path_index[matches[0]]
            if binding["property"] == "localEulerAnglesRaw":
                if any(abs(curve_value(binding["channels"][a], t+clip["start"])) > 1e-4
                       for a in (1, 2) for t in times):
                    nonplanar.add(idx)
            elif binding["property"] == "m_LocalRotation":
                quaternion_bones.add(idx)
                if any(abs(curve_value(binding["channels"][a], t+clip["start"])) > 1e-5
                       for a in (1, 2) for t in times):
                    nonplanar.add(idx)
        def planar_chain(idx):
            while True:
                if idx in nonplanar:
                    return False
                parent = bone_map[idx]["parent"]
                if parent not in index:
                    return True
                idx = index[parent]
        for binding in clip["bindings"]:
            path = next(p for p in binding["paths"] if p in path_index)
            idx = path_index[path]
            bone = bones[idx]
            name = bone["name"]
            prop = binding["property"]
            if prop == "m_LocalRotation":
                # A 2D angle delta is not an exact delta to four stored quaternion curves.
                continue
            require(prop in ("m_LocalPosition", "m_LocalScale", "localEulerAnglesRaw"),
                    "Unsupported source binding: " + prop)
            source_axes = {"m_LocalPosition": [(2, "x", -PIXELS), (1, "y", PIXELS)],
                           "m_LocalScale": [(2, "x", 1/bone["scaleX"] if bone["scaleX"] else 0),
                                            (1, "y", 1/bone["scaleY"] if bone["scaleY"] else 0)],
                           "localEulerAnglesRaw": [(0, "value", 1)]}[prop]
            kind = {"m_LocalPosition": "translate", "m_LocalScale": "scale", "localEulerAnglesRaw": "rotate"}[prop]
            ts = [0, duration] if all(c["storage"] == "constant" for c in binding["channels"]) else times
            keys = []
            for time in ts:
                key = {"time": time}
                for axis, field, factor in source_axes:
                    value = curve_value(binding["channels"][axis], time+clip["start"])*factor
                    if prop == "m_LocalPosition":
                        value -= bone[field]
                    elif prop == "localEulerAnglesRaw":
                        value -= bone["rotation"]
                    key[field] = value
                keys.append(key)
            tracks.setdefault(name, {})[kind] = reduce_linear_keys(keys)
            for axis, field, factor in source_axes:
                ch = binding["channels"][axis]
                channels[name+"/"+kind+"/"+field] = {"scalar": binding["scalarOffset"]+axis,
                    "storage": ch["storage"], "factor": factor,
                    "editable": planar_chain(idx) and factor != 0,
                    "lockedReason": None if planar_chain(idx) else "3D rotation in this bone/ancestor; projection is not invertible"}
        # Preserve obvious flips/foreshortening in the preview of nonplanar local
        # transforms. These projected channels remain locked for Unity writeback.
        by_bone = {}
        for binding in clip["bindings"]:
            path = next(p for p in binding["paths"] if p in path_index)
            by_bone.setdefault(path_index[path], {})[binding["property"]] = binding
        for idx in nonplanar | quaternion_bones:
            if idx not in by_bone:
                continue
            original = bone_map[idx]
            bone = bones[idx]
            rotation_binding = by_bone[idx].get("localEulerAnglesRaw") or by_bone[idx].get("m_LocalRotation")
            scale_binding = by_bone[idx].get("m_LocalScale")
            rotate_keys, scale_keys, shear_keys, stats = projected_keys(
                original, bone, rotation_binding, scale_binding, clip["start"], duration, fps)
            preview_report.setdefault(clip["name"], {})[bone["name"]] = stats
            track = tracks.setdefault(bone["name"], {})
            track["rotate"], track["scale"], track["shear"] = (reduce_linear_keys(rotate_keys),
                        reduce_linear_keys(scale_keys), reduce_linear_keys(shear_keys))
            for kind, fields in [("rotate", ["value"]), ("scale", ["x", "y"])]:
                for field in fields:
                    token = bone["name"]+"/"+kind+"/"+field
                    if token not in channels:
                        channels[token] = {"scalar": None, "storage": "preview", "factor": 1,
                                           "editable": False, "lockedReason": "Projected preview channel"}
        holds = hold_parking_transitions(tracks, bones, duration, clip["sampleRate"])
        parking_report[clip["name"]] = holds
        animations[clip["name"]] = {"bones": tracks}
        mapping["animations"][clip["name"]] = {"pathID": clip["pathID"], "duration": duration,
                  "start": clip["start"], "channels": channels,
                  "previewProjection": "continuous-signed-axes/adaptive-matrix-v1",
                  "previewParkingHolds": holds}
    document = {"skeleton": {"hash": sha(raw)[:24], "spine": spine_version,
                    "images": "./images/", "fps": fps, "audio": ""},
                "bones": bones, "slots": slots,
                "skins": [{"name": "default", "attachments": attachments}], "animations": animations}
    dest.mkdir(parents=True)
    (dest/"source").mkdir()
    (dest/"editable/images").mkdir(parents=True)
    (dest/"baseline/images").mkdir(parents=True)
    (dest/"return").mkdir()
    (dest/"source/model.bundle").write_bytes(raw)
    pixel_hashes = {}
    for txid, texture in textures.items():
        image = objects[int(txid)].read().image.convert("RGBA")
        filename = texture["image"]+".png"
        image.save(dest/"editable/images"/filename)
        shutil.copyfile(dest/"editable/images"/filename, dest/"baseline/images"/filename)
        pixel_hashes[txid] = sha(image.tobytes())
    write_json(dest/"editable/character.json", document)
    write_json(dest/"baseline/generated.json", document)
    write_json(dest/"mapping.json", mapping)
    manifest = {"format": FORMAT, "model": model, "sourceSha256": sha(raw),
                "spineVersion": spine_version, "adapter": "unity-character/2",
                "mappingSha256": sha((dest/"mapping.json").read_bytes()),
                "generatedSha256": sha((dest/"baseline/generated.json").read_bytes()),
                "imagePixelSha256": pixel_hashes[primary_texture["pathID"]], "imagePixelSha256s": pixel_hashes,
                "objects": {str(i): {"type": o.type.name, "sha256": sha(o.get_raw_data())} for i, o in objects.items()},
                "editorBaselineVerified": False}
    write_json(dest/"source-manifest.json", manifest)
    write_json(dest/"props.json", {"props": []})
    write_json(dest/"preview-projection-report.json", preview_report)
    write_json(dest/"preview-parking-report.json", parking_report)
    write_json(dest/"source-inspection.json", data["inspection"])
    summary = {"project": str(dest), "bones": len(bones), "meshAttachments": len(attachments),
               "repeatUvAttachments": sum(any(a["previewUvTileOffset"]) for a in mapping["attachments"].values()),
               "animations": len(animations), "sourceObjects": len(objects), "textures": len(textures),
               "editableAnimationChannels": sum(c["editable"] for a in mapping["animations"].values() for c in a["channels"].values()),
               "lockedAnimationChannels": sum(not c["editable"] for a in mapping["animations"].values() for c in a["channels"].values()),
               "editorImportVerified": False, "note": "3D weapon preview and animated depth sorting are approximations; original 3D data retained for writing."}
    write_json(dest/"export-report.json", summary)
    from .workspace import write_helpers
    write_helpers(dest, spine_version)
    return summary

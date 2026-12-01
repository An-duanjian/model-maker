"""Validate Spine edits, patch only affected Unity objects, verify before output."""
from __future__ import annotations

import copy
import json
import math
import shutil
import struct
import sys
from pathlib import Path

from .common import (ROOT, FORMAT, PIXELS, require, sha, read_json, write_json, number,
                     near, inside, skins, BridgeError)
from .animation import changes_for_clip, add_curve_deltas
from .bundle import load_bundle

sys.path.insert(0, str(ROOT/"analysis/unity-deps"))
import UnityPy
from PIL import Image
from UnityPy.helpers.MeshHelper import MeshHandler


def verify_project(project):
    project = Path(project).resolve()
    manifest = read_json(project/"source-manifest.json")
    require(manifest["format"] == FORMAT, "Unsupported bridge project version")
    protected = [("source/model.bundle", "sourceSha256"),
                     ("mapping.json", "mappingSha256"),
                     ("baseline/generated.json", "generatedSha256")]
    if "referenceSha256" in manifest:
        protected.append(("source/reference.bundle", "referenceSha256"))
    for rel, key in protected:
        require(sha((project/rel).read_bytes()) == manifest[key], "Project integrity mismatch: " + rel)
    return project, manifest, read_json(project/"mapping.json"), read_json(project/"baseline/generated.json")


def named(items, label):
    require(isinstance(items, list), "Invalid " + label)
    result = {x["name"]: x for x in items}
    require(len(result) == len(items), "Duplicate names in " + label)
    return result


def check_structure(base, edited, mapping, props, setup_tolerance=1e-4):
    require(edited.get("skeleton", {}).get("spine", "").split(".")[:2] == mapping["spineVersion"].split(".")[:2],
            "Spine JSON major/minor version mismatch")
    require(not (set(edited)-{"skeleton", "bones", "slots", "skins", "animations"}),
            "Unsupported skeleton sections: constraints, events, etc.")
    bb, eb = named(base["bones"], "bones"), named(edited["bones"], "bones")
    require(set(bb) == set(eb), "Original bone identity changed")
    defaults = {"x": 0, "y": 0, "rotation": 0, "scaleX": 1, "scaleY": 1,
                "shearX": 0, "shearY": 0, "length": 0}
    for name, b in bb.items():
        e = eb[name]
        require(e.get("parent") == b.get("parent"), "Bone reparenting is not supported: " + name)
        require(not (set(e)-{"name", "parent", "x", "y", "rotation", "scaleX", "scaleY", "shearX", "shearY", "length", "color", "icon", "skin", "inherit", "transform"}),
                "Unsupported bone fields: " + name)
        require(not e.get("skin", False) and e.get("inherit", "normal") == "normal"
                and e.get("transform", "normal") == "normal", "Changed bone inheritance")
        for key, default in defaults.items():
            require(near(number(e.get(key, default)), number(b.get(key, default)), setup_tolerance),
                    "Setup bone transform changed; use animation mode: " + name + "/" + key)
    bs, es = named(base["slots"], "slots"), named(edited["slots"], "slots")
    prop_slots = {p["slot"] for p in props}
    require(set(es) == set(bs) | prop_slots and len(prop_slots) == len(props), "Unregistered/removed slots")
    require([x for x in es if x in bs] == list(bs), "Existing slot draw order changed")
    for name, b in bs.items():
        e = es[name]
        require(not (set(e)-{"name", "bone", "attachment", "color", "dark", "blend", "visible"}), "Unsupported slot fields")
        require("visible" not in e or isinstance(e["visible"], bool), "Invalid slot visibility metadata")
        require(e.get("bone") == b["bone"] and e.get("attachment") == b["attachment"], "Existing slot attachment changed")
        require(e.get("color", "ffffffff").lower() == "ffffffff" and not e.get("dark")
                and e.get("blend", "normal") == "normal", "Existing slot appearance changed")
    require(set(skins(edited)) == {"default"}, "Only the mapped default skin is supported")
    attachments = skins(edited)["default"]
    require(set(attachments) == set(mapping["attachments"]) | prop_slots, "Unknown/removed attachments")
    for name in mapping["attachments"]:
        require(set(attachments[name]) == {name}, "Existing attachment renamed or replaced")
    require(set(edited.get("animations", {})) == set(base["animations"]), "Animation removed/added/renamed")


def parse_weighted(attachment, bone_count):
    uv = attachment["uvs"]
    require(len(uv) % 2 == 0, "Invalid mesh UV array")
    v = attachment["vertices"]
    require(len(v) > len(uv), "Original attachment must remain weighted")
    groups, pos = [], 0
    for _ in range(len(uv)//2):
        count = v[pos]
        require(isinstance(count, (int, float)) and not isinstance(count, bool)
                and math.isfinite(count) and int(count) == count and 0 < count <= 16,
                "Invalid influence count")
        count = int(count)
        pos += 1
        group = []
        for _ in range(count):
            require(pos+4 <= len(v), "Truncated weighted vertices")
            bi, x, y, w = v[pos:pos+4]
            require(isinstance(bi, (int, float)) and not isinstance(bi, bool)
                    and math.isfinite(bi) and int(bi) == bi and 0 <= bi < bone_count,
                    "Invalid weight bone index")
            group.append((int(bi), number(x), number(y), number(w)))
            pos += 4
        groups.append(group)
    require(pos == len(v), "Extra weighted vertex data")
    return groups


def collect_vertices(base, edited, mapping, *, position_tolerance=1e-4,
                     weight_tolerance=1e-6, allow_triangle_reorder=False,
                     allow_editor_uv_edge_clamp=False):
    before, after = skins(base)["default"], skins(edited)["default"]
    original_index = {b["spineName"]: b["spineIndex"] for b in mapping["bones"]}
    base_indices = [original_index[b["name"]] for b in base["bones"]]
    edited_indices = [original_index[b["name"]] for b in edited["bones"]]
    changes = {}
    for name, info in mapping["attachments"].items():
        b, e = before[name][name], after[name][name]
        require(e.get("type", "region") == "mesh" and e.get("path", name) == b["path"], "Changed attachment type/path")
        require(not (set(e)-{"type", "path", "uvs", "triangles", "vertices", "hull", "edges", "width", "height", "color"}),
                "Unsupported mesh fields: " + name)
        require(e.get("color", "ffffffff").lower() == "ffffffff", "Mesh color edit is not supported")
        triangles_match = e["triangles"] == b["triangles"]
        if not triangles_match and allow_triangle_reorder:
            from collections import Counter
            def triangle_set(value):
                require(len(value) % 3 == 0, "Invalid triangle data: " + name)
                oriented = []
                for i in range(0, len(value), 3):
                    tri = tuple(value[i:i+3])
                    require(all(isinstance(v, (int, float)) and int(v) == v
                                and 0 <= int(v) < len(b["uvs"])//2 for v in tri),
                            "Invalid triangle index: " + name)
                    oriented.append(min(tri, tri[1:]+tri[:1], tri[2:]+tri[:1]+tri[1:2]))
                return Counter(oriented)
            triangles_match = triangle_set(e["triangles"]) == triangle_set(b["triangles"])
        require(triangles_match and e.get("hull", 0) == b.get("hull", 0), "Mesh topology changed: " + name)
        def uv_matches(x, y, component):
            if near(number(x), y, 1e-6):
                return True
            if not allow_editor_uv_edge_clamp:
                return False
            texture = mapping.get("textures", {}).get(info.get("textureID"), mapping.get("texture", {}))
            dimension = texture.get("width" if component % 2 == 0 else "height", 0)
            # Spine editor 4.x clamps tiny out-of-atlas UVs to the nearest edge.
            # Keep this exception to at most four atlas pixels, and only when
            # the exported value is exactly that edge. Never use it for edits.
            tolerance = 4 / dimension if dimension else 0
            return ((-tolerance <= y < 0 and near(number(x), 0, 1e-6)) or
                    (1 < y <= 1+tolerance and near(number(x), 1, 1e-6)))
        require(len(e["uvs"]) == len(b["uvs"]) and
                all(uv_matches(x, y, i) for i, (x, y) in enumerate(zip(e["uvs"], b["uvs"]))),
                "UV mapping changed: " + name)
        bg, eg = parse_weighted(b, len(base["bones"])), parse_weighted(e, len(base["bones"]))
        bg = [sorted([(base_indices[i], x, y, w) for i, x, y, w in group]) for group in bg]
        eg = [sorted([(edited_indices[i], x, y, w) for i, x, y, w in group]) for group in eg]
        require(len(bg) == len(eg) == len(info["vertexIDs"]), "Vertex count changed")
        mesh = mapping["meshes"][info["meshID"]]
        for vi, bgroup, egroup in zip(info["vertexIDs"], bg, eg):
            require(len(bgroup) == len(egroup), "Weights changed")
            results = []
            for (bi, bx, by, bw), (ei, ex, ey, ew) in zip(bgroup, egroup):
                require(bi == ei and near(bw, ew, weight_tolerance), "Bone weights changed: " + name)
                if near(ex, bx, position_tolerance) and near(ey, by, position_tolerance):
                    results.append((0.0, 0.0))
                    continue
                require(info["editableVertices"], "3D mesh part cannot be reshaped through this projection: " + name)
                bone_id = mapping["bones"][bi]["pathID"]
                local_bi = info.get("boneTransformIDs", mesh["boneTransformIDs"]).index(bone_id)
                m = mesh["bindPoses"][local_bi]
                # Original X/depth is fixed. Solve bind YZ delta for source YZ delta.
                a, b_, c, d = m["e11"], m["e12"], m["e21"], m["e22"]
                det = a*d-b_*c
                require(abs(det) > 1e-8, "Singular projected binding")
                dy, dz = (ey-by)/PIXELS, -(ex-bx)/PIXELS
                results.append(((d*dy-b_*dz)/det, (-c*dy+a*dz)/det))
            if not any(abs(y)+abs(z) > 1e-7 for y, z in results):
                continue
            dy, dz = results[0]
            # JSON vertex coordinates are decimal-rounded by Spine. Allow one
            # tiny floating-point epsilon at the configured position tolerance.
            consistency_tolerance = max(2e-6, position_tolerance) + 1e-6
            require(all(abs(y-dy) <= consistency_tolerance and abs(z-dz) <= consistency_tolerance
                        for y, z in results),
                    "Inconsistent weighted bind coordinates for original vertex %s/%d" % (info["meshID"], vi))
            value = list(mesh["positions"][vi])
            value[1] += dy
            value[2] += dz
            key = (info["meshID"], vi)
            require(key not in changes or all(near(x, y, 2e-6) for x, y in zip(changes[key], value)), "Conflicting duplicate source vertex edits")
            changes[key] = value
    return changes


def editor_animation_value_matches(original, current, kind):
    """Bound editor-only translation rounding by the native float32 spacing."""
    original, current = number(original), number(current)
    tolerance = 0.006
    if kind == "translate":
        # Spine 4.3.23 stores coordinates as float32 and normalizes relative
        # translations on import/export. Large parking coordinates can lose
        # up to two float32 ULPs, plus the JSON export's decimal rounding.
        # Reproduced independently from protected 205420 JSON. Do not apply
        # this exception to key times, rotations/scales, or actual edit deltas.
        try:
            native = struct.unpack("<f", struct.pack("<f", original))[0]
        except (OverflowError, struct.error):
            return False
        if not math.isfinite(native):
            return False
        ulp = math.ldexp(1.0, max(-149, math.frexp(abs(native))[1]-24))
        tolerance = max(tolerance, 2*ulp+0.005)
    return near(original, current, tolerance)


def verify_editor_baseline(generated, exported, mapping):
    """Accept only Spine 4.3.23 serialization precision/ordering normalization."""
    check_structure(generated, exported, mapping, [], setup_tolerance=0.006)
    require(not collect_vertices(generated, exported, mapping, position_tolerance=0.006,
                                 weight_tolerance=1e-5, allow_triangle_reorder=True,
                                 allow_editor_uv_edge_clamp=True),
            "Baseline contains vertex edits")
    for name, info in mapping["animations"].items():
        before = generated["animations"][name].get("bones", {})
        after = exported["animations"][name].get("bones", {})
        require(set(before) == set(after), "Baseline animation bone set changed: " + name)
        for bone, tracks in before.items():
            require(set(tracks) == set(after[bone]), "Baseline animation tracks changed: " + name+"/"+bone)
            for kind, keys in tracks.items():
                result = after[bone][kind]
                require(len(keys) == len(result), "Baseline animation key count changed: " + name+"/"+bone)
                fields = set().union(*(set(k)-{"time", "curve"} for k in keys+result))
                defaults = {field: (1 if kind == "scale" else 0) for field in fields}
                for i, (original, current) in enumerate(zip(keys, result)):
                    require(abs(original.get("time", 0)-current.get("time", 0)) <= 1e-5,
                            "Baseline animation key time changed: " + name+"/"+bone)
                    for field in fields:
                        require(editor_animation_value_matches(original.get(field, defaults[field]),
                                                               current.get(field, defaults[field]), kind),
                                "Baseline contains animation edits: " + name+"/"+bone+"/"+kind)
                    if current.get("curve") not in (None, "stepped"):
                        raise BridgeError("Unsupported baseline curve: " + name+"/"+bone+"/"+kind)
                    require(original.get("curve") != "stepped" or current.get("curve") == "stepped",
                            "Baseline removed preview parking hold: " + name+"/"+bone+"/"+kind)
                    if current.get("curve") == "stepped" and original.get("curve") != "stepped" and i+1 < len(result):
                        require(all(near(number(current.get(field, defaults[field])),
                                         number(result[i+1].get(field, defaults[field])), 0.006)
                                    for field in fields),
                                "Baseline changed linear interpolation to stepped: " + name+"/"+bone+"/"+kind)


def patch_mesh(tree, obj, vertices):
    data = obj.read()
    helper = MeshHandler(data)
    streams = helper.get_streams(data.m_VertexData.m_Channels, data.m_VertexData.m_VertexCount)
    channel = data.m_VertexData.m_Channels[0]
    require(channel.format == 0 and channel.dimension == 3, "Only original float32 XYZ vertex streams supported")
    stream = streams[channel.stream]
    if tree["m_StreamData"]["path"]:
        from UnityPy.helpers.ResourceReader import get_resource_data
        external = tree["m_StreamData"]
        raw = bytearray(get_resource_data(external["path"], obj.assets_file, external["offset"], external["size"]))
        tree["m_StreamData"] = {"path": "", "offset": 0, "size": 0}
    else:
        raw = bytearray(tree["m_VertexData"]["m_DataSize"])
    for vi, value in vertices.items():
        struct.pack_into("<3f", raw, stream.offset+vi*stream.stride+channel.offset, *value)
    tree["m_VertexData"]["m_DataSize"] = bytes(raw)
    # Preserve original conservative bounds; expand only when edited points exceed them.
    def expand(box):
        for a, axis in enumerate("xyz"):
            low = box["m_Center"][axis]-box["m_Extent"][axis]
            high = box["m_Center"][axis]+box["m_Extent"][axis]
            nlow = min(low, *(v[a] for v in vertices.values()))
            nhigh = max(high, *(v[a] for v in vertices.values()))
            if nlow < low or nhigh > high:
                box["m_Center"][axis] = (nlow+nhigh)/2
                box["m_Extent"][axis] = (nhigh-nlow)/2
    expand(tree["m_LocalAABB"])
    for sub in tree["m_SubMeshes"]:
        expand(sub["localAABB"])
    # Per-bone bounds are also expressed in original bind coordinates.
    if tree.get("m_BonesAABB"):
        helper.process()
        from .common import point
        for vi, value in vertices.items():
            weights = helper.m_BoneWeights[vi] if helper.m_BoneWeights is not None else [1.0]
            for bi, weight in zip(helper.m_BoneIndices[vi], weights):
                if weight <= 1e-8:
                    continue
                bp = tree["m_BindPose"][bi]
                bind = point([[bp["e%d%d" % (r, c)] for c in range(4)] for r in range(4)], value)
                box = tree["m_BonesAABB"][bi]
                for axis, v in zip("xyz", bind):
                    box["m_Min"][axis] = min(box["m_Min"][axis], v)
                    box["m_Max"][axis] = max(box["m_Max"][axis], v)


def writeback(project, edited_path, output, images=None, *, extra_props=()):
    project, manifest, mapping, generated = verify_project(project)
    edited = read_json(edited_path)
    baseline_path = project/"baseline/editor-export.json"
    base = read_json(baseline_path) if baseline_path.exists() else generated
    if baseline_path.exists():
        require(sha(baseline_path.read_bytes()) == manifest.get("editorBaselineSha256"), "Editor baseline hash mismatch")
    props_doc = read_json(project/"props.json")
    require(set(props_doc) == {"props"}, "Unknown prop configuration")
    props = props_doc["props"] + list(extra_props)
    check_structure(base, edited, mapping, props)
    vertices = collect_vertices(base, edited, mapping, allow_triangle_reorder=True)
    dst = Path(output).resolve()
    require(not dst.exists(), "Output already exists")
    require(not dst.is_relative_to(project/"source") and not dst.is_relative_to(project/"baseline"), "Protected project output location")
    original = (project/"source/model.bundle").read_bytes()
    env, source_integrity = load_bundle(original)
    objects = {o.path_id: o for o in env.objects}
    trees, report_changes = {}, []
    def tree(oid):
        return trees.setdefault(oid, objects[oid].read_typetree())
    grouped = {}
    for (mid, vi), value in vertices.items():
        grouped.setdefault(mid, {})[vi] = value
    for mid, values in grouped.items():
        patch_mesh(tree(int(mid)), objects[int(mid)], values)
        report_changes.append({"kind": "vertices", "pathID": mid, "count": len(values)})
        for oid, obj in list(objects.items()):
            if obj.type.name != "SkinnedMeshRenderer":
                continue
            rt = obj.read_typetree()
            if str(rt["m_Mesh"]["m_PathID"]) != mid:
                continue
            before = copy.deepcopy(rt["m_AABB"])
            for axis, ai in zip("xyz", range(3)):
                low = before["m_Center"][axis]-before["m_Extent"][axis]
                high = before["m_Center"][axis]+before["m_Extent"][axis]
                nlow = min(low, *(v[ai] for v in values.values()))
                nhigh = max(high, *(v[ai] for v in values.values()))
                if nlow < low or nhigh > high:
                    rt["m_AABB"]["m_Center"][axis] = (nlow+nhigh)/2
                    rt["m_AABB"]["m_Extent"][axis] = (nhigh-nlow)/2
            if before != rt["m_AABB"]:
                trees[oid] = rt
                report_changes.append({"kind": "expandedRendererBounds", "pathID": str(oid)})
    for name, info in mapping["animations"].items():
        changes = changes_for_clip(base["animations"][name], edited["animations"][name], info)
        if changes:
            applied = add_curve_deltas(tree(int(info["pathID"])), changes, info["start"], info["duration"])
            report_changes.append({"kind": "animation", "name": name, "channels": applied})
    image_dir = Path(images).resolve() if images else project/"editable/images"
    textures = mapping.get("textures", {mapping["texture"]["pathID"]: mapping["texture"]})
    hashes = manifest.get("imagePixelSha256s", {mapping["texture"]["pathID"]: manifest["imagePixelSha256"]})
    changed_textures = []
    for texture_id, texture in textures.items():
        image_path = inside(image_dir, texture["image"]+".png")
        with Image.open(image_path) as im:
            require(im.size == (texture["width"], texture["height"]), "Original atlas dimensions changed: "+texture["image"])
            im = im.convert("RGBA")
            if sha(im.tobytes()) != hashes[texture_id]:
                obj = objects[int(texture_id)]
                data = obj.read()
                data.set_image(im, target_format=texture["unityFormat"], mipmap_count=texture["mipCount"])
                data.save()
                changed_textures.append(int(texture_id))
                report_changes.append({"kind": "texture", "pathID": texture_id,
                                       "format": texture["unityFormat"], "lossyReencoding": texture["unityFormat"] not in (3, 4, 5, 14)})
    added = []
    if props:
        from .props import add_props
        added = add_props(project, env, objects, trees, mapping, edited, props, image_dir)
        report_changes.append({"kind": "props", "objects": added})
    expected = {}
    for oid, t in trees.items():
        expected[oid] = sha(objects[oid].save_typetree(t))
    for oid in changed_textures:
        expected[oid] = sha(objects[oid].data)
    for item in added:
        expected[int(item["pathID"])] = sha(objects[int(item["pathID"])].data)
    raw = env.file.save(packer="lz4") if report_changes else original
    reloaded, output_integrity = load_bundle(raw)
    ro = {o.path_id: o for o in reloaded.objects}
    require(set(ro) == set(objects), "Serialized object set changed unexpectedly")
    untouched = 0
    for oid, obj in ro.items():
        want = expected.get(oid, manifest["objects"].get(str(oid), {}).get("sha256"))
        require(want is not None and sha(obj.get_raw_data()) == want, "Unexpected object bytes: " + str(oid))
        obj.read_typetree(check_read=True)
        untouched += oid not in expected
    require(sha((project/"source/model.bundle").read_bytes()) == manifest["sourceSha256"], "Source changed during conversion")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("xb") as f:
        f.write(raw)
    report = {"inputSha256": manifest["sourceSha256"], "outputSha256": sha(raw),
              "output": str(dst), "noEditByteIdentical": not report_changes and raw == original,
              "editedExistingObjects": len(expected)-len(added), "addedObjects": len(added),
              "untouchedObjectsByteVerified": untouched, "allObjectsReparsed": True,
              "editorBaselineVerified": manifest["editorBaselineVerified"], "changes": report_changes,
              "playbackVerified": False}
    write_json(dst.with_suffix(dst.suffix+".validation.json"), report)
    return report

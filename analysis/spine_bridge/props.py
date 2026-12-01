"""Create rigid planar accessories from registered Spine region/mesh attachments."""
from __future__ import annotations

import copy
import math
import struct

from .common import require, number, inside, skins, PIXELS

import attrs
import UnityPy
from PIL import Image


def ref(oid=0):
    return {"m_FileID": 0, "m_PathID": oid}


def add_props(project, env, objects, trees, mapping, document, props, image_dir):
    own_templates = not (project/"source/reference.bundle").exists()
    reference = env if own_templates else UnityPy.load((project/"source/reference.bundle").read_bytes())
    templates = {}
    for obj in reference.objects:
        templates.setdefault(obj.type.name, obj)
    target = next(o.assets_file for o in objects.values())
    renderer_kind = "SkinnedMeshRenderer" if own_templates else "MeshRenderer"
    require(renderer_kind in templates, "No compatible renderer template for accessories")
    require(target.header.version == templates[renderer_kind].assets_file.header.version,
            "Accessory template serialized version mismatch")
    next_id = max([i for i in objects if i > 0]+[0])+1
    require(next_id+len(props)*7 < 2**63, "No free PathID space")
    added = []
    def clone(kind, value, template=None):
        nonlocal next_id
        original = template or templates[kind]
        matching = next((i for i, t in enumerate(target.types) if t.class_id == original.class_id), None)
        if matching is None:
            # Native type nodes are immutable parser metadata and cannot be pickled.
            target.types.append(copy.copy(original.serialized_type))
            matching = len(target.types)-1
        obj = attrs.evolve(original, assets_file=target, reader=target.reader,
                           path_id=next_id, type_id=matching, serialized_type=target.types[matching],
                           byte_start=0, byte_size=0, data=None)
        next_id += 1
        target.objects[obj.path_id] = obj
        objects[obj.path_id] = obj
        obj.save_typetree(value)
        added.append({"pathID": str(obj.path_id), "type": kind})
        return obj.path_id
    bnames = {b["spineName"]: b for b in mapping["bones"]}
    slots = {s["name"]: s for s in document["slots"]}
    attachments = skins(document)["default"]
    source_mesh = next(o for o in objects.values() if o.type.name == "Mesh")
    source_texture = objects[int(mapping["texture"]["pathID"])]
    source_mat = next(o for o in objects.values() if o.type.name == "Material"
                      and any(v["m_Texture"]["m_PathID"] == source_texture.path_id
                              for _, v in o.read_typetree()["m_SavedProperties"]["m_TexEnvs"]))
    for prop in props:
        require(set(prop) == {"slot", "attachment", "depth"}, "Prop requires slot, attachment, depth only")
        slot_name, attachment_name = prop["slot"], prop["attachment"]
        require(slot_name not in mapping["attachments"], "Prop conflicts with original slot")
        slot = slots[slot_name]
        require(not (set(slot)-{"name", "bone", "attachment", "color", "blend"}), "Unsupported prop slot fields")
        require(slot["bone"] in bnames, "Prop parent must be an original bone")
        require(set(attachments[slot_name]) == {attachment_name}, "Prop must have exactly one registered attachment")
        a = attachments[slot_name][attachment_name]
        require(slot.get("attachment") == attachment_name, "Prop setup attachment missing")
        require(slot.get("blend", "normal") == "normal" and slot.get("color", "ffffffff").lower() == "ffffffff",
                "Prop slot blend/color unsupported")
        path = a.get("path", attachment_name)
        image = inside(image_dir, path+".png")
        with Image.open(image) as im:
            im = im.convert("RGBA")
            width, height = im.size
            require(width <= 8192 and height <= 8192, "Oversized prop image")
            pixels = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
        depth = number(prop["depth"], "prop local depth")
        require(abs(depth) <= 10, "Unreasonable prop local depth")
        kind = a.get("type", "region")
        if kind == "region":
            require(not (set(a)-{"type", "path", "x", "y", "rotation", "scaleX", "scaleY", "width", "height", "color"}), "Unsupported region fields")
            require(a.get("color", "ffffffff").lower() == "ffffffff", "Unsupported prop color")
            w, h = number(a.get("width", width)), number(a.get("height", height))
            require(w > 0 and h > 0, "Invalid prop region size")
            sx, sy = number(a.get("scaleX", 1)), number(a.get("scaleY", 1))
            angle = math.radians(number(a.get("rotation", 0)))
            x, y = number(a.get("x", 0)), number(a.get("y", 0))
            positions = []
            for u, v in [(-w/2, -h/2), (w/2, -h/2), (w/2, h/2), (-w/2, h/2)]:
                px = x+math.cos(angle)*u*sx-math.sin(angle)*v*sy
                py = y+math.sin(angle)*u*sx+math.cos(angle)*v*sy
                positions.append([0, py/PIXELS, -px/PIXELS])
            uvs = [[0, 0], [1, 0], [1, 1], [0, 1]]
            indices = [0, 1, 2, 2, 3, 0]
        else:
            require(kind == "mesh", "Only rigid region/unweighted mesh accessories supported")
            require(not (set(a)-{"type", "path", "uvs", "triangles", "vertices", "hull", "edges", "width", "height", "color"}), "Unsupported prop mesh fields")
            require(len(a["vertices"]) == len(a["uvs"]) and len(a["vertices"]) % 2 == 0,
                    "Prop mesh must be unweighted and attached to one original bone")
            require(a.get("color", "ffffffff").lower() == "ffffffff", "Unsupported prop color")
            positions = [[0, number(a["vertices"][i+1])/PIXELS, -number(a["vertices"][i])/PIXELS]
                         for i in range(0, len(a["vertices"]), 2)]
            uvs = [[number(a["uvs"][i]), 1-number(a["uvs"][i+1])] for i in range(0, len(a["uvs"]), 2)]
            indices = a["triangles"]
            require(len(indices) % 3 == 0 and all(isinstance(i, int) and 0 <= i < len(positions) for i in indices), "Invalid prop triangles")
        require(3 <= len(positions) <= 65535, "Prop mesh vertex limit exceeded")
        parent = int(bnames[slot["bone"]]["pathID"])
        if own_templates:
            positions = [[depth, p[1], p[2]] for p in positions]
        for animation in document["animations"].values():
            require(slot_name not in animation.get("slots", {}), "Animated prop visibility is not implemented")
        name = "spine_prop_"+slot_name
        tex = copy.deepcopy(source_texture.read_typetree())
        tex.update(m_Name=name, m_Width=width, m_Height=height, m_TextureFormat=4,
                   m_MipCount=1, m_CompleteImageSize=len(pixels))
        tex["image data"] = pixels
        if "m_MipMap" in tex:
            tex["m_MipMap"] = False
        tex["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
        tid = clone("Texture2D", tex, source_texture)
        mat = copy.deepcopy(source_mat.read_typetree())
        mat["m_Name"] = name
        for key, value in mat["m_SavedProperties"]["m_TexEnvs"]:
            if key == "_MainTex":
                value["m_Texture"] = ref(tid)
                value["m_Scale"], value["m_Offset"] = {"x": 1, "y": 1}, {"x": 0, "y": 0}
        mid = clone("Material", mat, source_mat)
        mesh = copy.deepcopy(source_mesh.read_typetree())
        mesh["m_Name"] = name
        for field in ("m_BindPose", "m_BoneNameHashes", "m_BonesAABB"):
            mesh[field] = []
        mesh["m_VariableBoneCountWeights"] = {"m_Data": []}
        mesh["m_RootBoneNameHash"] = 0
        mesh["m_IndexFormat"] = 0
        mesh["m_IndexBuffer"] = struct.pack("<%dH" % len(indices), *indices)
        vertex_bytes = b"".join(struct.pack("<3f2f", *p, *uv) for p, uv in zip(positions, uvs))
        channels = [{"stream": 0, "offset": 0, "format": 0, "dimension": 0} for _ in range(14)]
        channels[0] = {"stream": 0, "offset": 0, "format": 0, "dimension": 3}
        channels[4] = {"stream": 0, "offset": 12, "format": 0, "dimension": 2}
        if own_templates:
            identity = {"e%d%d" % (r, c): float(r == c) for r in range(4) for c in range(4)}
            mesh["m_BindPose"] = [identity]
            vertex_bytes = b"".join(struct.pack("<3f2f4f4I", *p, *uv, 1, 0, 0, 0, 0, 0, 0, 0) for p, uv in zip(positions, uvs))
            channels[12] = {"stream": 0, "offset": 20, "format": 0, "dimension": 4}
            channels[13] = {"stream": 0, "offset": 36, "format": 10, "dimension": 4}
        mesh["m_VertexData"] = {"m_VertexCount": len(positions), "m_Channels": channels, "m_DataSize": vertex_bytes}
        # Clear optional packed geometry/blend shapes copied from the source template.
        for packed in mesh.get("m_CompressedMesh", {}).values():
            if isinstance(packed, dict) and "m_NumItems" in packed:
                packed["m_NumItems"], packed["m_Data"] = 0, []
        for field in mesh.get("m_Shapes", {}):
            if isinstance(mesh["m_Shapes"][field], list):
                mesh["m_Shapes"][field] = []
        lo = [min(p[i] for p in positions) for i in range(3)]
        hi = [max(p[i] for p in positions) for i in range(3)]
        box = {"m_Center": dict(zip("xyz", [(a+b)/2 for a, b in zip(lo, hi)])),
               "m_Extent": dict(zip("xyz", [(b-a)/2 for a, b in zip(lo, hi)]))}
        mesh["m_LocalAABB"] = box
        mesh["m_SubMeshes"] = [{"firstByte": 0, "indexCount": len(indices), "topology": 0,
                               "baseVertex": 0, "firstVertex": 0, "vertexCount": len(positions), "localAABB": copy.deepcopy(box)}]
        mesh["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
        mesh_id = clone("Mesh", mesh, source_mesh)
        gid, transform_id, filter_id, renderer_id = next_id, next_id+1, next_id+2, next_id+(2 if own_templates else 3)
        component_ids = (transform_id, renderer_id) if own_templates else (transform_id, filter_id, renderer_id)
        go = {"m_Component": [{"component": ref(i)} for i in component_ids],
              "m_Layer": 0, "m_Name": name, "m_Tag": 0, "m_IsActive": True}
        require(clone("GameObject", go) == gid, "Prop ID allocation failed")
        transform = {"m_GameObject": ref(gid), "m_LocalRotation": {"x": 0, "y": 0, "z": 0, "w": 1},
                     "m_LocalPosition": {"x": 0 if own_templates else depth, "y": 0, "z": 0}, "m_LocalScale": {"x": 1, "y": 1, "z": 1},
                     "m_Children": [], "m_Father": ref(parent)}
        clone("Transform", transform)
        if not own_templates:
            clone("MeshFilter", {"m_GameObject": ref(gid), "m_Mesh": ref(mesh_id)})
        renderer = copy.deepcopy(templates[renderer_kind].read_typetree())
        renderer["m_GameObject"], renderer["m_Materials"] = ref(gid), [ref(mid)]
        renderer["m_Enabled"] = True
        renderer["m_CastShadows"] = renderer["m_ReceiveShadows"] = 0
        if own_templates:
            renderer.update(m_Mesh=ref(mesh_id), m_Bones=[ref(parent)], m_RootBone=ref(parent),
                            m_AABB=copy.deepcopy(box), m_BlendShapeWeights=[])
        clone(renderer_kind, renderer)
        pt = trees.setdefault(parent, objects[parent].read_typetree())
        pt["m_Children"].append(ref(transform_id))
    # Rebuild each existing preload range without losing any old entry. Append
    # accessory dependencies to the chr prefab's range only.
    bundle_obj = next(o for o in objects.values() if o.type.name == "AssetBundle")
    bundle = trees.setdefault(bundle_obj.path_id, bundle_obj.read_typetree())
    old = bundle["m_PreloadTable"]
    new_table = []
    for key, info in bundle["m_Container"]:
        segment = old[info["preloadIndex"]:info["preloadIndex"]+info["preloadSize"]]
        selected_root = mapping.get("sourceRoot", {}).get("gameObjectID")
        if (str(info.get("asset", {}).get("m_PathID")) == selected_root if selected_root else key.endswith("/chr.prefab")):
            segment = segment+[ref(int(x["pathID"])) for x in added]
        info["preloadIndex"], info["preloadSize"] = len(new_table), len(segment)
        new_table.extend(segment)
    bundle["m_PreloadTable"] = new_table
    return added

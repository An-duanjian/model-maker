"""Discover a character hierarchy and decode its resources directly from a bundle."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import zlib

from .common import require, sha
from .bundle import load_bundle
from .clip import decode_clip
from UnityPy.helpers.MeshHelper import MeshHandler


def image_name(name, oid):
    clean = re.sub(r"[^\w.-]", "_", name).strip(".")[:100]
    return (clean or "texture")+"__"+str(oid)


def extract_source(path, root=None):
    path = Path(path).resolve()
    raw = path.read_bytes()
    env, integrity = load_bundle(raw)
    objects = {o.path_id: o for o in env.objects}
    trees = {i: o.read_typetree(check_read=True) for i, o in objects.items()}
    transforms = {i: t for i, t in trees.items() if objects[i].type.name == "Transform"}
    gos = {i: t for i, t in trees.items() if objects[i].type.name == "GameObject"}
    go_transform = {t["m_GameObject"]["m_PathID"]: i for i, t in transforms.items()}
    children = defaultdict(list)
    for i, t in transforms.items():
        parent = t["m_Father"]["m_PathID"]
        require(parent == 0 or parent in transforms, "External parent Transform is unsupported")
        children[parent].append(i)
    paths = {}
    def getpath(i, visited=None):
        if not i:
            return ""
        if i in paths:
            return paths[i]
        visited = set() if visited is None else visited
        require(i not in visited, "Cyclic source Transform hierarchy")
        visited.add(i)
        t = transforms[i]
        name = gos[t["m_GameObject"]["m_PathID"]]["m_Name"]
        paths[i] = "/".join(filter(None, (getpath(t["m_Father"]["m_PathID"], visited), name)))
        return paths[i]
    for i in transforms:
        getpath(i)
    def subtree(i):
        found, todo = set(), [i]
        while todo:
            current = todo.pop()
            require(current not in found, "Cyclic source subtree")
            found.add(current)
            todo.extend(children[current])
        return found
    renderers = {i: t for i, t in trees.items() if objects[i].type.name in ("SkinnedMeshRenderer", "MeshRenderer")}
    filters = {t["m_GameObject"]["m_PathID"]: t for i, t in trees.items() if objects[i].type.name == "MeshFilter"}
    def renderer_mesh(t):
        reference = t.get("m_Mesh") or filters.get(t["m_GameObject"]["m_PathID"], {}).get("m_Mesh") or {}
        return reference.get("m_PathID", 0) if reference.get("m_FileID", 0) == 0 else 0
    def texture_for_material(oid):
        material = trees.get(oid, {})
        envs = dict(material.get("m_SavedProperties", {}).get("m_TexEnvs", []))
        for key in ("_MainTex", "_BaseMap", "_BaseColorMap"):
            entry = envs.get(key, {})
            ref = entry.get("m_Texture", {})
            if ref.get("m_PathID") in objects and not ref.get("m_FileID", 0):
                return ref["m_PathID"], entry
        return None, None
    candidates = []
    animator_roots = {go_transform[t["m_GameObject"]["m_PathID"]]
                      for i, t in trees.items() if objects[i].type.name == "Animator"}
    for tid in sorted(animator_roots or set(children[0])):
        ids = subtree(tid)
        rs = [(i, t) for i, t in renderers.items() if go_transform.get(t["m_GameObject"]["m_PathID"]) in ids and renderer_mesh(t)]
        textured = sum(any(texture_for_material(m["m_PathID"])[0] for m in t.get("m_Materials", [])) for _, t in rs)
        maxbones = max([len(t.get("m_Bones", [])) for _, t in rs]+[0])
        candidates.append({"transformID": str(tid), "path": paths[tid], "renderers": len(rs),
                           "texturedRenderers": textured, "maxBones": maxbones,
                           "score": (textured, maxbones, len(rs))})
    if root is not None:
        matches = [i for i in transforms if str(i) == str(root) or paths[i] == root or gos[transforms[i]["m_GameObject"]["m_PathID"]]["m_Name"] == root]
        require(len(matches) == 1, "--root must identify exactly one Transform by ID or hierarchy path")
        selected = matches[0]
    else:
        require(candidates, "No character root found")
        candidates.sort(key=lambda c: c["score"], reverse=True)
        require(candidates[0]["texturedRenderers"] > 0, "No textured character renderer found")
        require(len(candidates) == 1 or candidates[0]["score"] != candidates[1]["score"],
                "Ambiguous character roots; specify --root: "+", ".join(c["path"] for c in candidates))
        selected = int(candidates[0]["transformID"])
    ids = subtree(selected)
    rootpath = paths[selected]
    nodes = []
    for i in ids:
        t = transforms[i]
        gid = t["m_GameObject"]["m_PathID"]
        nodes.append({"pathID": str(i), "gameObjectID": str(gid), "name": gos[gid]["m_Name"],
                      "path": paths[i], "relativePath": paths[i][len(rootpath):].lstrip("/"),
                      "parent": str(t["m_Father"]["m_PathID"]), "active": gos[gid]["m_IsActive"],
                      "position": t["m_LocalPosition"], "rotation": t["m_LocalRotation"], "scale": t["m_LocalScale"]})
    require(len({n["relativePath"] for n in nodes}) == len(nodes), "Duplicate bone paths cannot resolve animation hashes")
    hashes = defaultdict(set)
    hashes[0].add("")
    for node in nodes:
        relative = node["relativePath"]
        hashes[zlib.crc32(relative.encode("utf8", "surrogateescape"))].add(relative)
    meshes, textures, components, warnings = [], {}, [], []
    used_meshes = defaultdict(int)
    for rid, renderer in sorted(renderers.items()):
        tid = go_transform.get(renderer["m_GameObject"]["m_PathID"])
        if tid not in ids:
            continue
        mid = renderer_mesh(renderer)
        require(mid in objects, "Renderer has missing/external mesh: "+str(rid))
        mesh = objects[mid].read()
        handler = MeshHandler(mesh)
        handler.process()
        bone_ids = [str(b["m_PathID"]) for b in renderer.get("m_Bones", [])]
        bindposes = trees[mid].get("m_BindPose", [])
        skinned = objects[rid].type.name == "SkinnedMeshRenderer"
        if skinned:
            require(bone_ids and all(int(i) in ids for i in bone_ids), "Renderer bones escape the selected root")
            weights, indices = handler.m_BoneWeights, handler.m_BoneIndices
            if weights is None and indices is not None and all(len(row) == 1 for row in indices):
                # Unity's optimized rigid skin stores one joint and an implicit weight of 1.
                weights = [[1.0] for _ in indices]
            require(weights is not None and indices is not None, "Missing source skin weights")
        else:
            bone_ids = [str(tid)]
            bindposes = [{"e%d%d" % (r, c): float(r == c) for r in range(4) for c in range(4)}]
            weights = [[1, 0, 0, 0] for _ in handler.m_Vertices]
            indices = [[0, 0, 0, 0] for _ in handler.m_Vertices]
        require(handler.m_UV0 and len(handler.m_UV0) == len(handler.m_Vertices), "Missing source UV0")
        triangles = handler.get_triangles()
        materials = renderer.get("m_Materials", [])
        require(materials, "Renderer has no material")
        submeshes = []
        for si, faces in enumerate(triangles):
            material = materials[min(si, len(materials)-1)]
            require(material.get("m_FileID", 0) == 0, "External material is unsupported")
            txid, texenv = texture_for_material(material["m_PathID"])
            require(txid is not None, "Material lacks a supported base texture: "+str(material["m_PathID"]))
            require(objects[txid].type.name == "Texture2D", "Base texture is not Texture2D")
            texture = objects[txid].read()
            if str(txid) not in textures:
                textures[str(txid)] = {"pathID": str(txid), "image": image_name(texture.m_Name, txid),
                                      "width": texture.m_Width, "height": texture.m_Height,
                                      "unityFormat": texture.m_TextureFormat, "mipCount": texture.m_MipCount}
            scale, offset = texenv.get("m_Scale", {"x": 1, "y": 1}), texenv.get("m_Offset", {"x": 0, "y": 0})
            settings = trees[txid].get("m_TextureSettings", {})
            wrap = [settings.get("m_WrapU", settings.get("m_WrapMode")),
                    settings.get("m_WrapV", settings.get("m_WrapMode"))]
            # Preserve original UV in Unity; texture transforms affect preview only.
            uvs = [[v[0]*scale["x"]+offset["x"], v[1]*scale["y"]+offset["y"]] for v in handler.m_UV0]
            submeshes.append({"triangles": faces, "textureID": str(txid), "uv": uvs,
                              "textureWrap": wrap, "materialID": str(material["m_PathID"])})
        geometry = {"pathID": str(mid), "name": mesh.m_Name, "rendererID": str(rid), "rendererType": objects[rid].type.name,
                    "positions": handler.m_Vertices, "uv": handler.m_UV0, "boneIndices": indices,
                    "boneWeights": weights, "bindPoses": bindposes, "boneTransformIDs": bone_ids,
                    "submeshes": submeshes, "triangles": triangles}
        meshes.append(geometry)
        used_meshes[mid] += 1
        components.append({"pathID": str(rid), "script": objects[rid].type.name, "data": renderer})
    require(meshes, "Selected root has no supported mesh")
    for geo in meshes:
        # Avoid collisions for shared mesh instances or repeated mesh names.
        geo["previewName"] = re.sub(r"[^\w.-]", "_", geo["name"])+"__r"+geo["rendererID"]
    clips, names = [], set()
    for oid, obj in sorted(objects.items()):
        if obj.type.name != "AnimationClip":
            continue
        tree = trees[oid]
        require("m_MuscleClip" in tree, "Legacy animation storage is unsupported: "+tree.get("m_Name", str(oid)))
        clip = decode_clip(tree, hashes)
        original_name = clip["name"]
        if clip["name"] in names:
            clip["name"] += "__"+str(oid)
        names.add(clip["name"])
        filtered = []
        skipped = 0
        for binding in clip["bindings"]:
            if binding["property"] not in ("m_LocalPosition", "m_LocalScale", "localEulerAnglesRaw", "m_LocalRotation") or not binding["paths"]:
                skipped += 1
                continue
            require(len(binding["paths"]) == 1, "Ambiguous animation binding hash")
            filtered.append(binding)
        clip["bindings"] = filtered
        clip["pathID"] = str(oid)
        clip["sourceName"] = original_name
        if skipped:
            warnings.append({"animation": clip["name"], "bindingsPreservedWithoutPreview": skipped})
        if filtered:
            clips.append(clip)
    return {"raw": raw, "env": env, "objects": objects, "nodes": nodes, "geometry": meshes,
            "components": components, "textures": textures, "clips": sorted(clips, key=lambda c: c["name"]),
            "root": {"transformID": str(selected), "gameObjectID": str(transforms[selected]["m_GameObject"]["m_PathID"]), "path": rootpath},
            "inspection": {"source": str(path), "sha256": sha(raw), "integrity": integrity,
                           "root": rootpath, "candidates": candidates, "meshes": len(meshes),
                           "textures": len(textures), "animations": len(clips), "warnings": warnings}}

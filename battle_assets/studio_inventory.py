"""Read-only editor inventory and large project transport. Source files stay untouched."""
from collections import Counter
from collections.abc import Mapping
from threading import Lock
import json
import re

from contract import read_json, require


def read_mapping(path):
    # Some bridge projects repeat exactly the same mesh bone array in every attachment.
    # Decode the identical arrays once. Keep differing arrays, including their order, intact.
    if path.stat().st_size < 32 * 1024 * 1024:
        return read_json(path)
    raw = path.read_bytes()
    key = b'"boneTransformIDs":'
    start = raw.find(key)
    end = raw.find(b']', start + len(key)) + 1
    if start < 0 or end <= start or end - start > 2**20 or b'NaN' in raw:
        return read_json(path)
    sample = raw[start + len(key):end]
    if not re.fullmatch(rb'\["-?\d+"(?:,"-?\d+")*\]', sample):
        return read_json(path)
    shared = json.loads(sample)
    # NaN here is an internal token only, never accepted from the project itself.
    def constant(value):
        require(value == 'NaN', '工程含非有限数值')
        return shared

    compact = bytearray()
    prev = 0
    while start >= 0:
        pos = start + len(key)
        if raw.startswith(sample, pos):
            compact.extend(raw[prev:pos])
            compact.extend(b'NaN')
            prev = pos + len(sample)
        start = raw.find(key, max(prev, pos))
    compact.extend(raw[prev:])
    return json.loads(compact, parse_constant=constant)


class MeshViews(Mapping):
    """Keep the original st.mesh[id] interface. Decode only requested mesh geometry."""
    def __init__(self, actor, attachments, decode):
        self.objects = {str(o.path_id): o for o in actor.of('Mesh')}
        self.attachments = attachments
        self.decode = decode
        self.loaded = {}
        self.locked = {}
        self.lock = Lock()

    def __len__(self):
        return len(self.objects)

    def __iter__(self):
        return iter(self.objects)

    def __getitem__(self, key):
        with self.lock:
            if key not in self.loaded:
                row = self.decode(self.objects[key], self.attachments)
                row['locked'] = sorted(self.locked.get(key, ()))
                self.loaded[key] = row
            return self.loaded[key]

    def inventory(self):
        result = {}
        for mid, obj in self.objects.items():
            mesh = obj.read()
            if any(s.topology != 0 for s in mesh.m_SubMeshes) or not mesh.m_VertexData.m_VertexCount:
                row = self[mid]
                result[mid] = dict(name=row['name'], vertices=len(row['positions']), faces=len(row['triangles']))
            else:
                result[mid] = dict(name=mesh.m_Name, vertices=mesh.m_VertexData.m_VertexCount,
                                   faces=sum(s.indexCount // 3 for s in mesh.m_SubMeshes))
        return result


def inventory(st):
    parts = st.pose_data['parts']
    locks = Counter(p['lock'] for p in parts if p['lock'])
    channels = dict(keys=0, whole=0, preview=0, locked=0)
    reasons = Counter()
    for clip, animation in st.mapping['animations'].items():
        for token, ch in animation['channels'].items():
            writable = st.writable_channel(clip, token, ch)
            if writable:
                channels['whole' if writable[1] else 'keys'] += 1
            elif ch.get('storage') == 'preview' or ch.get('scalar') is None:
                channels['preview'] += 1
            else:
                channels['locked'] += 1
                if token.split('/')[0] in st.locked_bones:
                    reasons['保护只读部件'] += 1
                elif ch.get('factor') == 0:
                    reasons['初始缩放为零'] += 1
                elif '3D rotation' in (ch.get('lockedReason') or ''):
                    reasons['三维旋转无法逆投影'] += 1
                else:
                    reasons['缺少可写绑定或关键帧'] += 1
    renderer_parts = Counter(p['renderer'] for p in parts)
    renderers = []
    for kind in ('SkinnedMeshRenderer', 'MeshRenderer'):
        for obj in st.actor.of(kind):
            mats = obj.read_typetree().get('m_Materials', [])
            renderers.append(dict(id=str(obj.path_id), kind=kind, slots=len(mats), parts=renderer_parts[str(obj.path_id)]))
    return dict(bones=len(st.pose_data['bones']), clips=len(st.clip_rates), meshes=len(st.mesh),
                materials=len(st.actor.of('Material')), renderers=renderers,
                protectedBones=len(st.locked_bones), channels=channels, channelReasons=dict(reasons),
                parts=dict(total=len(parts), editable=len(parts)-sum(locks.values()), locked=sum(locks.values()),
                           skin=sum(p['inherit'] for p in parts), repeat=sum(p['repeatUV'] for p in parts),
                           adjusted=sum(p['adjustedUV'] for p in parts), reasons=dict(locks)),
                cameras=dict(loaded=bool(st.np), positions=len(st.npd['cameraPositions']),
                             curves=sum(c['editable'] and any(k['key'] for k in c['keys']) for c in st.sc.values())))


def mesh_bytes(mesh):
    """Little-endian JSON header length, padded header, XYZ, UV, indices and locks."""
    from array import array
    import struct
    import sys
    header = json.dumps({k: mesh[k] for k in ('name', 'texture')} |
                        {k: len(mesh[k]) for k in ('positions', 'uv', 'triangles', 'locked')}).encode()
    header += b' ' * (-(4 + len(header)) % 8)
    data = bytearray(struct.pack('<I', len(header)) + header)
    for key, kind in [('positions', 'd'), ('uv', 'd'), ('triangles', 'I'), ('locked', 'I')]:
        rows = mesh[key]
        values = array(kind, rows if key == 'locked' else (v for row in rows for v in row))
        if sys.byteorder == 'big':
            values.byteswap()
        data.extend(values.tobytes())
    return bytes(data)

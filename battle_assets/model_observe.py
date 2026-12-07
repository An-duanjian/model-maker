"""Read-only Model Maker observations. Python standard library; no editor or network access."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from copy import deepcopy
import json
from math import cos, isfinite, radians, sin
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SCHEMA = 'model-maker.observation/v1'
PROPOSAL_SCHEMA = 'model-maker.proposal/v1'


def channel_sample(keys, time, field, default):
    # Same projection preview interpolation as studio-v4/render.js, not Unity playback.
    i = bisect_right(keys or (), time, key=lambda key: key.get('time', 0)) - 1
    if i < 0:
        return default
    a = keys[i]
    value = a.get(field, default)
    if i + 1 == len(keys) or a.get('curve') == 'stepped':
        return value
    b = keys[i + 1]
    start = a.get('time', 0)
    return value + (b.get(field, default) - value) * (time - start) / (
        b.get('time', 0) - start
    )


def preview_tracks(tracks, edits):
    """Apply indexed changes first, then full channel lists, matching the editor preview."""
    tracks = deepcopy(tracks)
    lists = {}
    for token, ed in edits.items():
        bone, kind, field = token.split('/')
        channels = tracks[bone]
        name = kind + field if kind + field in channels else kind
        f = 'value' if name != kind else field
        if isinstance(ed, list):
            lists.setdefault((bone, kind, name), {})[f] = ed
        else:
            for index, value in ed.items():
                channels[name][int(index)][f] = value
    for (bone, kind, name), fields in lists.items():
        old = tracks[bone][name]
        curves = {
            f: [{'time': t, f: v} for t, v in fields[f]] if f in fields else old
            for f in (('x', 'y') if name in ('translate', 'scale') else ('value',))
        }
        times = sorted({k.get('time', 0) for keys in curves.values() for k in keys})
        default = 1 if kind == 'scale' else 0
        tracks[bone][name] = [
            {'time': t}
            | {f: channel_sample(c, t, f, default) for f, c in curves.items()}
            for t in times
        ]
    return tracks


def pose_sample(bones, tracks, time):
    """Return local and world affine matrices in projected editor units (Y up)."""
    result = {}
    for bone in bones:
        name = bone['name']
        channels = tracks.get(name, {})

        def sample(kind, field, default):
            key = kind + field
            if key in channels:
                return channel_sample(channels[key], time, 'value', default)
            return channel_sample(channels.get(kind), time, field, default)

        x = bone.get('x', 0) + sample('translate', 'x', 0)
        y = bone.get('y', 0) + sample('translate', 'y', 0)
        r = bone.get('rotation', 0) + sample('rotate', 'value', 0)
        sx = bone.get('scaleX', 1) * sample('scale', 'x', 1)
        sy = bone.get('scaleY', 1) * sample('scale', 'y', 1)
        rx = radians(r + bone.get('shearX', 0) + sample('shear', 'x', 0))
        ry = radians(r + 90 + bone.get('shearY', 0) + sample('shear', 'y', 0))
        a, b, c, d = cos(rx) * sx, cos(ry) * sy, sin(rx) * sx, sin(ry) * sy
        local = [a, b, c, d, x, y]
        if bone.get('parent') in result:
            A, B, C, D, X, Y = result[bone['parent']]['world']
            world = [
                A * a + B * c,
                A * b + B * d,
                C * a + D * c,
                C * b + D * d,
                A * x + B * y + X,
                C * x + D * y + Y,
            ]
        else:
            world = local.copy()
        result[name] = {'local': local, 'world': world}
    return result


class Observation:
    """An immutable packet supplied by a person, not a connection to a running editor."""

    def __init__(self, path):
        self.path = Path(path)
        self.model = self._json('model.json')
        if not isinstance(self.model, dict) or self.model.get('schema') != SCHEMA:
            raise ValueError('Unsupported Model Maker observation schema')
        self.parts = {p['id']: p for p in self.model['parts']}
        self.clips = {p['id']: p for p in self.model['clips']}

    def _read(self, member, limit):
        # No extraction, path selected by the protocol and bounded decompression.
        with ZipFile(self.path, 'r') as packet:
            entry = packet.getinfo(member)
            if entry.file_size > limit:
                raise ValueError(f'Observation member too large: {member}')
            return packet.read(entry)

    def _json(self, member):
        return json.loads(self._read(member, 64 * 1024 * 1024))

    def frame(self):
        return self._read('view.png', 4 * 1024 * 1024)

    def thumbnail(self, part):
        return self._read(f"parts/{self.parts[part]['index']}.png", 4 * 1024 * 1024)

    def action(self, clip):
        return self._json(f"actions/{self.clips[clip]['index']}.json")

    def proposal(self, summary, operations):
        """Build a proposal file's data, not a change to the editor or packet."""
        return {
            'schema': PROPOSAL_SCHEMA,
            'project': self.model['project'],
            'snapshot': self.model['snapshot'],
            'summary': summary,
            'operations': operations,
        }

    def sample(self, clip, time, bone=None):
        if not isfinite(time) or not 0 <= time <= self.clips[clip]['duration']:
            raise ValueError('Sampling time outside the action')
        pose = pose_sample(self.model['bones'], self.action(clip)['tracks'], time)
        return {
            'clip': clip,
            'time': time,
            'bones': {bone: pose[bone]} if bone else pose,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'packet', type=Path, help='observation ZIP exported from the editor'
    )
    cmds = parser.add_subparsers(dest='command', required=True)
    cmds.add_parser('info', help='part, bone, action and capability index')
    action = cmds.add_parser(
        'action', help='effective action tracks and editable channel rules'
    )
    action.add_argument('clip')
    sample = cmds.add_parser('sample', help='projected pose at a time in seconds')
    sample.add_argument('clip')
    sample.add_argument('time', type=float)
    sample.add_argument('--bone')
    frame = cmds.add_parser('frame', help='copy the captured model view to a new PNG')
    frame.add_argument('png', type=Path)
    thumb = cmds.add_parser(
        'thumbnail', help='copy the selected part thumbnail to a new PNG'
    )
    thumb.add_argument('part')
    thumb.add_argument('png', type=Path)
    plan = cmds.add_parser(
        'plan', help='wrap a JSON operations array as a version-bound proposal'
    )
    plan.add_argument('operations', type=Path)
    plan.add_argument('output', type=Path)
    plan.add_argument('--summary', default='')
    args = parser.parse_args()
    try:
        pack = Observation(args.packet)
        if args.command in ('thumbnail', 'frame'):
            data = (
                pack.thumbnail(args.part)
                if args.command == 'thumbnail'
                else pack.frame()
            )
            with args.png.open('xb') as f:
                f.write(data)
            return
        if args.command == 'plan':
            with args.operations.open(encoding='utf-8-sig') as f:
                operations = json.load(f)
            if not isinstance(operations, list) or not 1 <= len(operations) <= 12:
                raise ValueError('Supply a JSON array of 1–12 modeling operations')
            data = pack.proposal(args.summary, operations)
            text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
            with args.output.open('x', encoding='utf8') as f:
                f.write(text + '\n')
            return
        if args.command == 'info':
            data = pack.model
        elif args.command == 'action':
            data = pack.action(args.clip)
        else:
            data = pack.sample(args.clip, args.time, args.bone)
        print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
    except (BadZipFile, KeyError, OSError, ValueError) as e:
        parser.exit(2, f'{e}\n')


if __name__ == '__main__':
    main()

"""Independent animation assertions shared by development regressions."""

from __future__ import annotations
import bisect
import copy
import math
import struct


def expected_track(doc, clip, tok, edit=None):
    bone, kind, field = tok.split('/')
    tracks = doc['animations'][clip]['bones'].get(bone, {})
    split = kind + field
    keys = copy.deepcopy(tracks.get(split, tracks.get(kind, [])))
    field = 'value' if split in tracks else field
    default = 1 if kind == 'scale' else 0
    if isinstance(edit, list):
        return [{'time': t, 'value': v} for t, v in edit], 'value', 0
    for i, v in (edit or {}).items():
        keys[int(i)][field] = v
    return keys, field, default


def value(track, t):
    keys, field, default = track
    if not keys or t < keys[0].get('time', 0) - 1e-7:
        return default
    i = max(0, bisect.bisect_right([k.get('time', 0) for k in keys], t + 1e-7) - 1)
    a = keys[i]
    v = a.get(field, default)
    if i == len(keys) - 1 or a.get('curve') == 'stepped':
        return v
    b = keys[i + 1]
    ta, tb = a.get('time', 0), b.get('time', 0)
    curve = a.get('curve')
    if curve is None:
        return v + (b.get(field, default) - v) * (t - ta) / (tb - ta)
    offset = 4 if len(curve) == 8 and field == 'y' else 0
    x1, y1, x2, y2 = curve[offset : offset + 4]
    lo, hi = 0.0, 1.0
    for _ in range(40):
        u = (lo + hi) / 2
        x = (1 - u) ** 3 * ta + 3 * (1 - u) ** 2 * u * x1 + 3 * (1 - u) * u * u * x2 + u**3 * tb
        if x < t:
            lo = u
        else:
            hi = u
    u = (lo + hi) / 2
    return (
        (1 - u) ** 3 * v
        + 3 * (1 - u) ** 2 * u * y1
        + 3 * (1 - u) * u * u * y2
        + u**3 * b.get(field, default)
    )


def key_list_report(st, clip, edits, before, after, times, export_code):
    """Preserve the pre-existing golden report shape and rounded values."""
    from visual_studio import getkeys
    from analysis.spine_bridge.common import timeline_value

    def error(a, b):
        return max(
            abs(timeline_value(a[0], t, a[1], a[2]) - timeline_value(b[0], t, b[1], b[2]))
            for t in times
        )

    bones = {tok.split('/')[0] for tok in edits}
    report = {'export': export_code, 'edited': {}, 'neighbours': {}, 'changed_elsewhere': []}
    for tok in sorted(st.mapping['animations'][clip]['channels']):
        if tok.split('/')[0] in bones:
            want = expected_track(st.doc, clip, tok, edits.get(tok))
            e = round(error(getkeys(after, clip, tok), want), 4)
            if tok in edits:
                report['edited'][tok] = [e, round(error(want, getkeys(st.doc, clip, tok)), 4)]
            else:
                report['neighbours'][tok] = e
    for name, a in before['animations'].items():
        for b, ts in a['bones'].items():
            for kind, keys in ts.items():
                if (
                    not (name == clip and b in bones)
                    and after['animations'][name]['bones'][b][kind] != keys
                ):
                    report['changed_elsewhere'].append(f'{name}/{b}/{kind}')
    report['ok'] = (
        export_code == 0
        and not report['changed_elsewhere']
        and all(e < 1e-3 and size > 0.01 for e, size in report['edited'].values())
        and all(e < 1e-3 for e in report['neighbours'].values())
    )
    return report


def raw_scalars(tree):
    data = tree['m_MuscleClip']['m_Clip']['data']
    stream = data['m_StreamedClip']
    dense = data['m_DenseClip']
    result = [{'storage': 'streamed', 'records': []} for _ in range(stream['curveCount'])]
    raw = struct.pack('<%dI' % len(stream['data']), *stream['data'])
    at = 0
    while at < len(raw):
        t, count = struct.unpack_from('<fi', raw, at)
        at += 8
        assert count >= 0 and at + 20 * count <= len(raw), 'Malformed stream'
        for _ in range(count):
            i, a, b, c, v = struct.unpack_from('<i4f', raw, at)
            at += 20
            result[i]['records'].append((t, a, b, c, v))
    assert at == len(raw)
    for i in range(dense['m_CurveCount']):
        result.append(
            {
                'storage': 'dense',
                'begin': dense['m_BeginTime'],
                'rate': dense['m_SampleRate'],
                'values': dense['m_SampleArray'][i :: dense['m_CurveCount']],
            }
        )
    result.extend({'storage': 'constant', 'value': v} for v in data['m_ConstantClip']['data'])
    return result


def raw_value(s, t):
    if s['storage'] == 'constant':
        return s['value']
    if s['storage'] == 'dense':
        vs = s['values']
        frame = min(len(vs) - 1, max(0, (t - s['begin']) * s['rate']))
        i = int(frame)
        return vs[i] + (vs[min(i + 1, len(vs) - 1)] - vs[i]) * (frame - i)
    rs = s['records']
    i = max(0, bisect.bisect_right([r[0] for r in rs], t + 1e-7) - 1)
    time, a, b, c, v = rs[i]
    dt = max(0, t - time) if abs(time) < 1e20 else 0
    return ((a * dt + b) * dt + c) * dt + v


def probe_times(duration, rate, tracks, scalars, start):
    times = {0.0, duration}
    times.update(min(duration, i / (2 * rate)) for i in range(math.ceil(duration * rate * 2) + 1))
    for tr in tracks:
        times.update(k.get('time', 0) for k in tr[0])
    for s in scalars:
        if s['storage'] == 'streamed':
            times.update(r[0] - start for r in s['records'] if abs(r[0]) < 1e20)
        elif s['storage'] == 'dense':
            times.update(s['begin'] + i / s['rate'] - start for i in range(len(s['values'])))
    ts = sorted(t for t in times if 0 <= t <= duration)
    times.update((a + b) / 2 for a, b in zip(ts, ts[1:]))
    times.update(t + d for t in ts for d in (-1e-5, 1e-5) if 0 <= t + d <= duration)
    return sorted(t for t in times if 0 <= t <= duration)


def metadata(tree):
    tree = copy.deepcopy(tree)
    data = tree['m_MuscleClip']['m_Clip']['data']
    tree['m_MuscleClipSize'] -= 4 * len(data['m_StreamedClip']['data'])
    data['m_StreamedClip']['data'] = []
    data['m_DenseClip']['m_SampleArray'] = []
    data['m_ConstantClip']['data'] = []
    return tree


def roundtrip_report(st, draft, candidate, exported, source_export):
    from contract import Bundle, sha

    after = Bundle(candidate, 'actor')
    unexpected = []
    reports = {}
    edited_ids = {int(st.mapping['animations'][c]['pathID']) for c in draft['keys']}
    for oid, obj in st.actor.obj.items():
        if oid not in after.obj or (
            oid not in edited_ids and obj.get_raw_data() != after.obj[oid].get_raw_data()
        ):
            unexpected.append('object/' + str(oid))
    if after.obj.keys() != st.actor.obj.keys():
        unexpected.append('object-set')
    for clip, edits in draft['keys'].items():
        m = st.mapping['animations'][clip]
        oid = int(m['pathID'])
        source = st.actor.obj[oid].read_typetree()
        target = after.obj[oid].read_typetree()
        if metadata(source) != metadata(target):
            unexpected.append(clip + '/metadata')
        left, right = raw_scalars(source), raw_scalars(target)
        changed = {m['channels'][tok]['scalar'] for tok in edits}
        if len(left) != len(right):
            unexpected.append(clip + '/scalar-count')
        for i, (a, b) in enumerate(zip(left, right)):
            if i not in changed and a != b:
                unexpected.append(f'{clip}/scalar/{i}')
        for tok, ed in edits.items():
            ch = m['channels'][tok]
            i, factor = ch['scalar'], ch['factor']
            orig = expected_track(st.doc, clip, tok)
            desired = expected_track(st.doc, clip, tok, ed)
            reread = expected_track(exported, clip, tok)
            base = expected_track(source_export, clip, tok)
            times = probe_times(
                m['duration'],
                st.clip_rates[clip],
                [orig, desired, reread],
                [left[i], right[i]],
                m['start'],
            )
            rw = ew = (0.0, 0.0, 0.0, 0.0)
            for t in times:
                want = (
                    raw_value(left[i], t + m['start'])
                    + (value(desired, t) - value(orig, t)) / factor
                )
                got = raw_value(right[i], t + m['start'])
                rw = max(rw, (abs(got - want) * abs(factor), t, want, got))
                want_delta = value(desired, t) - value(orig, t)
                got_delta = value(reread, t) - value(base, t)
                ew = max(ew, (abs(got_delta - want_delta), t, want_delta, got_delta))
            reports[clip + '/' + tok] = {
                'raw': rw,
                'reexport': ew,
                'probes': len(times),
                'storage': ch['storage'],
            }
    source_ok = sha(st.actor.path.read_bytes()) == st.man['sourceSha256']
    return {
        'channels': reports,
        'unexpectedChanges': unexpected,
        'sourceUnchanged': source_ok,
        'ok': source_ok
        and not unexpected
        and bool(reports)
        and all(r['raw'][0] < 1e-3 and r['reexport'][0] < 1e-3 for r in reports.values()),
    }


def synthetic_storage_report():
    """API-level mixed storage fixture; not proof of real Unity bundle import."""
    from analysis.spine_bridge.animation import changes_for_clip, add_curve_deltas

    frames = []
    for t in (-3.4028234663852886e38, 0.25, 0.75, 1.25, 3.4028234663852886e38):
        frames.append(struct.pack('<fi', t, 2))
        for i in range(2):
            frames.append(struct.pack('<i4f', i, 0.125, -0.25, 0.5, 2 + i))
    packed = b''.join(frames) + struct.pack('<fi', math.inf, 0)
    tree = {
        'm_MuscleClipSize': 1024 + len(packed),
        'm_MuscleClip': {
            'm_Clip': {
                'data': {
                    'm_StreamedClip': {
                        'curveCount': 2,
                        'data': list(struct.unpack('<%dI' % (len(packed) // 4), packed)),
                    },
                    'm_DenseClip': {
                        'm_CurveCount': 2,
                        'm_FrameCount': 5,
                        'm_BeginTime': 0.25,
                        'm_SampleRate': 4,
                        'm_SampleArray': [x for i in range(5) for x in (i * 0.1, 20 + i)],
                    },
                    'm_ConstantClip': {'data': [7.0, 11.0]},
                }
            }
        }
    }
    baseline = {
        'bones': {
            'b': {
                'translatex': [{'time': 0, 'value': 0}, {'time': 1, 'value': 0}],
                'translatey': [{'time': 0, 'value': 0}, {'time': 1, 'value': 0}],
                'rotate': [
                    {'time': 0, 'value': 0, 'curve': 'stepped'},
                    {'time': 0.6, 'value': 3},
                    {'time': 1, 'value': 5},
                ],
            }
        }
    }
    edited = copy.deepcopy(baseline)
    edited['bones']['b']['translatex'].insert(1, {'time': 0.375, 'value': 1})
    edited['bones']['b']['translatey'].insert(1, {'time': 0.25, 'value': 2})
    for k in edited['bones']['b']['rotate']:
        k['value'] += 3
    mapping = {
        'duration': 1,
        'channels': {
            tok: {
                'scalar': i,
                'storage': storage,
                'factor': factor,
                'editable': True,
                'lockedReason': None,
            }
            for tok, i, storage, factor in [
                ('b/translate/x', 0, 'streamed', -100),
                ('b/translate/y', 2, 'dense', 100),
                ('b/rotate/value', 4, 'constant', -180 / math.pi),
            ]
        },
    }
    target = copy.deepcopy(tree)
    add_curve_deltas(target, changes_for_clip(baseline, edited, mapping), 0.25, 1)
    written = target['m_MuscleClip']['m_Clip']['data']['m_StreamedClip']['data']
    assert written[-2:] == [0x7f800000, 0]
    assert target['m_MuscleClipSize'] - tree['m_MuscleClipSize'] == 28
    before, after = raw_scalars(tree), raw_scalars(target)
    reports = {}
    unchanged = all(before[i] == after[i] for i in (1, 3, 5)) and metadata(tree) == metadata(target)
    doc0 = {'animations': {'test': baseline}}
    doc1 = {'animations': {'test': edited}}
    for tok, ch in mapping['channels'].items():
        i = ch['scalar']
        a = expected_track(doc0, 'test', tok)
        b = expected_track(doc1, 'test', tok)
        worst = (0.0, 0.0, 0.0, 0.0)
        for t in probe_times(1, 4, [a, b], [before[i], after[i]], 0.25):
            want = raw_value(before[i], t + 0.25) + (value(b, t) - value(a, t)) / ch['factor']
            got = raw_value(after[i], t + 0.25)
            worst = max(worst, (abs(got - want) * abs(ch['factor']), t, want, got))
        reports[tok] = {'raw': worst, 'storage': ch['storage']}
    rejected = {}
    bad = copy.deepcopy(edited)
    bad['bones']['b']['translatey'][1]['time'] = 0.3
    try:
        add_curve_deltas(copy.deepcopy(tree), changes_for_clip(baseline, bad, mapping), 0.25, 1)
    except ValueError:
        rejected['dense_off_grid'] = True
    else:
        rejected['dense_off_grid'] = False
    bad = copy.deepcopy(edited)
    bad['bones']['b']['rotate'][0]['value'] += 1
    try:
        changes_for_clip(baseline, bad, mapping)
    except ValueError:
        rejected['curved_nonuniform_offset'] = True
    else:
        rejected['curved_nonuniform_offset'] = False
    return {
        'synthetic': True,
        'channels': reports,
        'untouchedExact': unchanged,
        'rejected': rejected,
        'ok': unchanged
        and all(rejected.values())
        and all(r['raw'][0] < 1e-3 for r in reports.values()),
    }

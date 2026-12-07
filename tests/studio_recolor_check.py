"""Check the renderer-private RGB guard on the 205420 fixture, including locked parts.

py -3.13 -B tests/studio_recolor_check.py <model-205420-project>
"""
from __future__ import annotations

import base64
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops

CODE = Path(__file__).resolve().parents[1] / 'battle_assets'
sys.path.insert(0, str(CODE))
from studio_recolor import allowed_mask, uv_mask
from visual_studio import Studio


def b64(im):
    blob = io.BytesIO()
    im.save(blob, format='PNG')
    return base64.b64encode(blob.getvalue()).decode()


def changed(im, xy, keep_alpha=True):
    result = im.copy()
    r, g, b, a = im.getpixel(xy)
    result.putpixel(xy, (r ^ 63, g, b, a) if keep_alpha else (r, g, b, a ^ 1))
    return b64(result)


def test(model, out):
    app = Studio(model, None, out)
    p = next(p for p in app.pose_data['parts'] if p['name'].endswith('_p031') and p['lock'])
    key = p['recolorSlot']
    assert not p['inherit'] and p['tex'] in app.locked_tex
    parts = app.recolor_slots[key]['parts']
    with Image.open(app.textures[p['tex']][0]) as im:
        original = im.convert('RGBA')
    alpha = original.getchannel('A')
    # The locked foot and the normal foot reuse the same UV patch. Recolor both together.
    candidates = {q['name'] for q in parts if 'joint_foot_' in q['anchor']}
    assert p['name'] in candidates
    allowed = allowed_mask(parts, candidates, alpha)
    own = ImageChops.multiply(allowed, uv_mask([p], alpha.size, padding=False))
    assert own.getbbox()
    x0, y0 = own.getbbox()[:2]
    point = next((x, y0) for x in range(x0, own.width) if own.getpixel((x, y0)))
    # Choose a protected texel that genuinely belongs to the unselected head.
    face = next(q for q in parts if q['name'].endswith('_p226'))
    face_mask = ImageChops.multiply(uv_mask([face], alpha.size, padding=False), alpha)
    fx, fy = face_mask.getbbox()[:2]
    face_point = next((x, fy) for x in range(fx, allowed.width) if face_mask.getpixel((x, fy)))
    d = app.empty()
    d['recolors'] = {key: {'parts': sorted(candidates), 'png': changed(original, point)}}
    assert app.preflight(d)['ok']
    d['recolors'][key]['png'] = changed(original, face_point)
    issue = app.preflight(d)['issues'][0]
    assert issue['code'] == 'recolor.invalid' and '目标以外' in issue['message'], issue
    d['recolors'][key]['png'] = changed(original, point, False)
    issue = app.preflight(d)['issues'][0]
    assert issue['code'] == 'recolor.invalid' and '透明度' in issue['message'], issue
    d['recolors'][key]['png'] = changed(original, point)
    d['textures'][p['tex']] = d['recolors'][key]['png']
    assert 'texture.locked' in {i['code'] for i in app.preflight(d)['issues']}


if __name__ == '__main__':
    with TemporaryDirectory(prefix='studio-rgb-') as folder:
        test(Path(sys.argv[1]), Path(folder))
    print('renderer RGB scope, alpha protection and original read-only lock passed')

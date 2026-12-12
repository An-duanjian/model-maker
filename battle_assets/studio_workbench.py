'''Empty workbench, local project opening and read-only actor import.'''

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from contract import ROOT, Bundle, require, sha
from studio_toolbox import model_lock

HERE = Path(__file__).resolve().parent


def page(assets):
    # Share the existing model-library dialog between both entry pages.
    editor = (assets / 'index.html').read_text('utf8')
    start = editor.index('<dialog id="libraryDialog"')
    end = editor.index('</dialog>', start) + len('</dialog>')
    return (
        (assets / 'workbench.html')
        .read_text('utf8')
        .replace('<!-- model-library-dialog -->', editor[start:end])
        .encode('utf8')
    )


def local_path(value, label, directory=True):
    require(isinstance(value, str) and value.strip(), '请选择' + label)
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in (chr(34), chr(39)):
        value = value[1:-1]
    path = Path(value)
    require(
        path.is_absolute() and not str(path).startswith(chr(92) * 2), '请选择本机绝对路径：' + label
    )
    path = path.resolve()
    require(path.is_dir() if directory else path.is_file(), label + '不存在：' + str(path))
    return path


def choose(kind):
    require(kind in ('model', 'np', 'bundle', 'parent'), '未知选择类型')
    executable = Path(sys.executable)
    if executable.stem.lower() == 'pythonw':
        executable = executable.with_name('python.exe')
    result = subprocess.run(
        [str(executable), '-B', '-X', 'utf8', str(HERE / 'studio_picker.pyw'), kind],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding='utf8',
        timeout=600,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    require(result.returncode == 0, '无法打开选择窗口；可直接粘贴路径。' + result.stderr[-500:])
    value = json.loads(result.stdout)
    require(isinstance(value, dict) and isinstance(value.get('path'), str), '选择窗口返回无效结果')
    return value


def import_actor(source, base):
    from analysis.spine_bridge.project import export_project

    bundle = Bundle(source, 'actor')
    digest, model_id = sha(bundle.raw), bundle.id
    del bundle
    cache = base / '本地导入'
    with model_lock(cache / (digest + '.lock')):
        folder = cache / digest
        model = folder / 'project'
        if not model.exists():
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                stage = Path(temp) / 'project'
                export_project(stage, model=model_id, source=source)
                require(
                    json.loads((stage / 'source-manifest.json').read_text('utf8'))['sourceSha256']
                    == digest,
                    '导入过程中原始模型包发生变化，请重新导入',
                )
                stage.rename(model)
        require(sha((model / 'source/model.bundle').read_bytes()) == digest, '本地导入缓存已损坏')
    return model


def open_local(data, library):
    from visual_studio import Studio

    mode = data.get('mode', 'project')
    app = None
    out = library.base
    require(mode in ('project', 'bundle'), '未知打开方式')
    if mode == 'bundle':
        source = local_path(data.get('model'), '原始角色模型包', directory=False)
        require(not data.get('np'), '导入模型包时请先不指定宝具工程')
        model, np = import_actor(source, library.base), None
    else:
        from studio_project import MANIFEST, open_work
        value = data.get('model')
        if isinstance(value, str) and Path(value.strip().strip('"\'')).name == MANIFEST:
            model = local_path(value, '作品清单', directory=False).parent
        else:
            model = local_path(value, '作品或角色工程文件夹')
        if (model / MANIFEST).is_file():
            require(not data.get('np'), '作品清单已记录宝具工程，请取消额外宝具选择')
            app = open_work(model)
            model, np, out = app.model, app.np, app.output.parent.parent
        else:
            np = local_path(data['np'], '宝具工程文件夹') if data.get('np') else None
        for name in (
            'mapping.json',
            'editable/character.json',
            'source-manifest.json',
            'source/model.bundle',
        ):
            require((model / name).is_file(), '不是完整的角色工程，缺少 ' + name)
    app = app or Studio(model, np, out)
    folder = (
        library.base
        / '本地会话'
        / hashlib.sha256(
            (str(model) + chr(0) + str(np) + chr(0) + app.fp + (chr(0) + str(out) if out != library.base else '')).encode('utf8')
        ).hexdigest()
    )
    folder.mkdir(parents=True, exist_ok=True)
    url = library.session(
        folder, model, np, out, None, app.id, app.man['sourceSha256'], project=app.fp
    )
    if mode == 'project' and out != library.base:
        from studio_project import recent_works
        recent_works(library.base,out.parent)
    return {'url': url, 'id': app.id, 'project': app.fp, 'imported': mode == 'bundle'}

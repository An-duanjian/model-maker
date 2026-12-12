"""Local model library for the battle editor. Only an explicit open may download a model."""

from __future__ import annotations
import contextlib, hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.request, uuid
from pathlib import Path
from contract import ROOT, SAMPLES, Bundle, require

REGIONS = ('Bilibili', 'Japan')
ID = re.compile(r'[0-9]{1,12}')
URL = re.compile(r'http://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9_-]{24}/')
HERE = Path(__file__).resolve().parent


def read(p):
    return json.loads(p.read_text('utf-8-sig'))


def write(p, value):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(value, 'utf8')
    os.replace(tmp, p)


def layout(home):
    home = Path(home)
    require(home.is_absolute() and not str(home).startswith('\\\\'), '请选择本机 Toolbox 安装目录')
    home = home.resolve()
    require(
        all(
            (home / f).is_file() for f in ('FGOAssetToolBox.exe', 'FGOAssetToolBox.dll', 'cfg.json')
        ),
        '安装目录应包含 FGOAssetToolBox.exe、DLL 和已初始化的 cfg.json',
    )
    wd = read(home / 'cfg.json').get('WorkDir')
    require(isinstance(wd, str) and wd.strip(), 'Toolbox 的 WorkDir 未设置')
    return home, (home / wd).resolve()


def names(p):
    if not p.is_file():
        return {}
    rows = read(p)
    rows = rows.get('ServantEntity', []) if isinstance(rows, dict) else rows
    out = {}
    for row in rows:
        v = {k.lower(): x for k, x in row.items()}
        num = str(v.get('id', ''))
        if not ID.fullmatch(num) or str(v.get('type')) == '6':
            continue
        labels = [str(v[k]) for k in ('name', 'battlename', 'ruby') if v.get(k)]
        if labels:
            out[num] = list(dict.fromkeys(labels))
    return out


class BusyError(ValueError):
    """Another process holds the same local resource."""


@contextlib.contextmanager
def model_lock(p, message='此模型正在另一个窗口下载或准备，请稍后再试'):
    import msvcrt

    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a+b') as f:
        if not f.tell():
            f.write(b'0')
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise BusyError(message) from e
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


class Library:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.store = self.base / 'Toolbox资源库'
        self.config = self.store / 'settings.json'

    def home(self):
        return read(self.config)['home'] if self.config.exists() else str(ROOT / 'FGOAssetToolBox')

    def settings(self):
        return {'home': self.home()}

    def configure(self, home):
        home, _ = layout(home)
        write(self.config, json.dumps({'home': str(home)}, ensure_ascii=False))
        return self.settings()

    def catalog(self, region):
        require(region in REGIONS, '未知区服')
        home, data = layout(self.home())
        r = data / region
        cat = r / 'AssetStorage.txt'
        dl = r / 'Download/Asset/Servants'
        local = (
            {p.name for p in dl.iterdir() if ID.fullmatch(p.name) and p.is_file()}
            if dl.is_dir()
            else set()
        )
        ids = {}
        ver = ''
        notes = []
        if cat.is_file():
            with cat.open(encoding='utf-8-sig') as f:
                require(
                    next(f, '').startswith('~'),
                    'Toolbox 清单未解析，请先在 Toolbox 更新并解析 AssetStorage',
                )
                ver = next(f, '').strip()
                require(ver.startswith('@'), 'Toolbox 清单缺少版本信息')
                for line in f:
                    cols = line.rstrip('\r\n').split(',')
                    if len(cols) < 5:
                        continue
                    match = re.fullmatch(r'Servants/([0-9]{1,12})', cols[4])
                    if not match:
                        continue
                    n = match[1]
                    require(n not in ids or ids[n] == cols, '同名模型清单冲突：' + n)
                    ids[n] = cols
        else:
            notes.append(
                '本区服尚无清单，仅显示本地缓存；请在 Toolbox 初始化并解析 AssetStorage 后刷新。'
            )
        try:
            primary = names(r / 'mstSvt.json')
        except (ValueError, OSError, TypeError, AttributeError):
            primary = {}
        if not primary:
            notes.append('缺少可用的本区服名称表；仍可按模型 ID 查找。')
        try:
            aliases = names(data / 'Bilibili/mstSvt.json') if region == 'Japan' else {}
        except (ValueError, OSError, TypeError, AttributeError):
            aliases = {}
        rows = []
        for n in sorted(set(ids) | local, key=lambda x: (int(x), x)):
            key = n if n in primary else n[:-2] + '00'
            labels = primary.get(key, [])
            alt = aliases.get(n, aliases.get(n[:-2] + '00', []))
            rows.append(
                {
                    'id': n,
                    'name': labels[0] if labels else '未关联名称',
                    'search': ' '.join(dict.fromkeys(labels + alt)),
                    'form': bool(labels and n != key),
                    'local': n in local,
                    'listed': n in ids,
                }
            )
        return {
            'home': str(home),
            'region': region,
            'rows': rows,
            'version': ver,
            'notes': notes,
            'localCount': len(local),
        }

    def dependencies(self, region, n, expected_home):
        from studio_dependencies import options

        require(region in REGIONS and isinstance(n, str) and ID.fullmatch(n), '无效模型')
        home, data = layout(self.home())
        require(str(home) == expected_home, '请刷新 Toolbox 设置')
        return options(data / region, n)

    def download(self, home, region, n):
        bridge = HERE / 'toolbox-bridge/runtime/ToolboxModel.dll'
        require(bridge.is_file(), 'Toolbox 下载桥未安装')
        try:
            r = subprocess.run(
                ['dotnet', str(bridge), str(home), region, *([n] if isinstance(n, str) else n)],
                cwd=home,
                capture_output=True,
                text=True,
                encoding='utf8',
                errors='replace',
                timeout=240,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except subprocess.TimeoutExpired as e:
            raise ValueError('Toolbox 下载超时；原工程未变，请检查网络及本区服清单后重试') from e
        require(
            r.returncode == 0,
            'Toolbox 下载失败：'
            + (r.stderr.strip() or r.stdout.strip() or str(r.returncode))[-1100:]
            + '。请核对 Toolbox 对应区服清单及网络。',
        )

    def prepare(self, source, region, n, digest, folder):
        known = SAMPLES
        sample = known / ('model-' + n)
        np = known / ('np-' + n)
        if (
            region == 'Bilibili'
            and (sample / 'source-manifest.json').is_file()
            and read(sample / 'source-manifest.json')['sourceSha256'] == digest
            and hashlib.sha256((sample / 'source/model.bundle').read_bytes()).hexdigest() == digest
        ):
            return (
                sample,
                (
                    np
                    if (np / 'sources.json').is_file()
                    and read(np / 'sources.json').get('actor') == digest
                    else None
                ),
                self.base,
            )
        model = folder / 'project'
        out = self.store / '草稿' / region
        if not model.exists():
            from analysis.spine_bridge.project import export_project

            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                stage = Path(tmp) / 'project'
                export_project(stage, model=n, source=source)
                require(
                    read(stage / 'source-manifest.json')['sourceSha256'] == digest,
                    '准备过程中 Toolbox 文件发生变化，请重新打开',
                )
                stage.rename(model)
        require(
            read(model / 'source-manifest.json')['sourceSha256'] == digest, '工程缓存与原包不一致'
        )
        return model, None, out

    def open(self, region, n, expected_home, app, current_url, dependencies=None):
        require(
            region in REGIONS and isinstance(n, str) and ID.fullmatch(n), '无效的区服或模型编号'
        )
        home, data = layout(self.home())
        require(str(home) == expected_home, 'Toolbox 设置已变化，请刷新模型列表')
        from studio_dependencies import plan, project as scene_project

        roles = plan(data / region, n, dependencies) if dependencies else {}
        downloaded_deps = []
        source = data / region / 'Download/Asset/Servants' / n
        with model_lock(self.store / 'locks' / f'{region}-{n}.lock'):
            downloaded = not source.is_file()
            if downloaded:
                require(
                    any(r['id'] == n and r['listed'] for r in self.catalog(region)['rows']),
                    '此区服清单没有该模型，请刷新列表',
                )
                self.download(home, region, n)
            require(source.is_file(), 'Toolbox 未生成目标文件')
            with source.open('rb') as f:
                require(
                    f.read(8) == b'UnityFS\0',
                    '已有缓存不是完整 UnityFS；不会覆盖，请在 Toolbox 核查该文件',
                )
            bundle = Bundle(source, 'actor')
            require(bundle.id == n, '模型内部编号与清单不符')
            digest = hashlib.sha256(bundle.raw).hexdigest()
            del bundle
            folder = self.store / '工程' / region / n / digest
            folder.mkdir(parents=True, exist_ok=True)
            model, np, out = self.prepare(source, region, n, digest, folder)
            if roles:
                files = {k: data / region / 'Download/Asset' / v for k, v in roles.items()}
                with contextlib.ExitStack() as stack:
                    for v in sorted(roles.values()):
                        stack.enter_context(
                            model_lock(
                                self.store
                                / 'locks'
                                / (region + '-' + v.replace('/', '_') + '.lock')
                            )
                        )
                    downloaded_deps = [v for k, v in roles.items() if not files[k].is_file()]
                    if downloaded_deps:
                        self.download(home, region, downloaded_deps)
                    np, folder = scene_project(folder, source, files, np)
            if app and app.model == model and app.np == np and app.output.parent.parent == out:
                url = current_url
            else:
                seed = (
                    app.output / 'draft.json'
                    if roles and app and app.model == model and app.output.parent.parent == out
                    else None
                )
                url = self.session(
                    folder,
                    model,
                    np,
                    out,
                    region,
                    n,
                    digest,
                    seed if seed and seed.is_file() else None,
                )
            return {
                'url': url,
                'id': n,
                'region': region,
                'downloaded': downloaded,
                'sha256': digest,
                'resources': roles,
                'downloadedDependencies': downloaded_deps,
            }

    def session(self, folder, model, np, out, region, n, digest, seed=None, project=None):
        from studio_observation import tool_version
        record = folder / 'session.txt'
        if record.exists():
            old = record.read_text('utf8').strip()
            if URL.fullmatch(old):
                try:
                    with urllib.request.urlopen(old + 'info', timeout=2) as r:
                        info = json.load(r)
                    if (
                        info.get('partAuthoring')
                        and info.get('tool',{}).get('build') == tool_version()['build']
                        and info.get('toolboxRegion') == region
                        and info.get('sourceSHA256') == digest
                        and (project is None or (info.get('project') == project
                             and Path(info.get('output', '')).resolve() == (out / project[:16] / 'studio-v4-surface').resolve()))
                    ):
                        return old
                except (OSError, ValueError):
                    pass
        ready = folder / ('ready-' + uuid.uuid4().hex + '.txt')
        log = folder / 'open.log'
        args = [
            sys.executable,
            '-B',
            '-X',
            'utf8',
            str(HERE / 'visual_studio.py'),
            '--model',
            str(model),
            '--output',
            str(out),
            '--library-base',
            str(self.base),
            '--info-file',
            str(ready),
        ] + (['--np', str(np)] if np else ['--model-only'])
        if region:
            args.extend(['--region', region])
        if seed:
            args.extend(['--seed-actor-draft', str(seed)])
        with log.open('w', encoding='utf8') as err:
            proc = subprocess.Popen(
                args,
                cwd=ROOT,
                stdout=err,
                stderr=err,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            deadline = time.monotonic() + 180
            try:
                while time.monotonic() < deadline:
                    if ready.is_file():
                        url = ready.read_text('utf8').strip()
                        if URL.fullmatch(url):
                            write(record, url)
                            return url
                    if proc.poll() is not None:
                        raise ValueError(
                            '模型无法在编辑器中打开：'
                            + log.read_text('utf8', errors='replace')[-750:]
                        )
                    time.sleep(0.15)
                raise ValueError('打开模型超时；当前编辑器与草稿未改变')
            except BaseException:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
                raise
            finally:
                ready.unlink(missing_ok=True)

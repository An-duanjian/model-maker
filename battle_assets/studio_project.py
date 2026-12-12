"""Movable, self-contained Model Maker works and their editing sessions."""
from contextlib import closing
import json
import hashlib
import re
from pathlib import Path
import shutil
import sqlite3
import tempfile
from uuid import uuid4

from contract import require

MANIFEST = 'model-maker.project.json'
SCHEMA = 'model-maker.work/1'


def work_paths(root):
    root = root.resolve()
    doc = json.loads((root / MANIFEST).read_text('utf-8-sig'))
    require(isinstance(doc, dict) and doc.get('schema') == SCHEMA and isinstance(doc.get('name'), str)
            and doc['name'].strip() and re.fullmatch(r'[0-9a-f]{32}', str(doc.get('id')))
            and re.fullmatch(r'[0-9a-f]{64}', str(doc.get('fingerprint'))), '无法识别作品清单')
    def child(key):
        require(isinstance(doc.get(key), str) and doc[key], '作品路径缺失：' + key)
        rel = Path(doc[key])
        path = (root / rel).resolve()
        require(not rel.anchor and path.is_relative_to(root) and path != root, '作品路径超出作品目录')
        return path
    model, np, session = child('model'), child('np') if doc.get('np') else None, child('session')
    require(session.parent == root and all(not a.is_relative_to(b) and not b.is_relative_to(a)
            for a, b in [(model, session)] + ([(np, session), (model, np)] if np else [])),
            '作品的源目录和会话目录必须独立')
    draft = session / doc['fingerprint'][:16] / 'studio-v4-surface' / 'draft.json'
    require(draft.is_file() and draft.resolve().is_relative_to(session), '作品草稿缺失或指向作品之外：' + str(draft))
    return doc, model, np, session


def current_work(app):
    session_root = app.output.parent.parent
    root = session_root.parent
    if (root / MANIFEST).is_file():
        doc, model, np, session = work_paths(root)
        if (model, np, session) == (app.model, app.np, session_root):
            require(doc['fingerprint'] == app.fp, '作品源文件与清单指纹不同')
            return root, doc
    return None, None


def open_work(root):
    from visual_studio import Studio
    doc, model, np, session = work_paths(root)
    app = Studio(model, np, session, expected=doc['fingerprint'])
    return app


def save_as(app, parent, name, draft):
    from visual_studio import Studio
    require(isinstance(name, str) and 0 < len(name) <= 100 and name == name.strip()
            and not any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
            and not name.endswith('.') and not Path(name).is_reserved(), '请输入有效的作品文件夹名称')
    target = parent / name
    require(not target.exists(), '同名作品已存在，请更换名称')
    require(not any(parent.is_relative_to(p) for p in [app.model, app.output] + ([app.np] if app.np else [])),
            '请选择源文件和当前会话以外的位置')
    app.validate(draft)
    root, source_doc = current_work(app)
    require(not root or not parent.is_relative_to(root), '请选择当前作品以外的保存位置')
    doc = {'schema': SCHEMA, 'id': uuid4().hex, 'name': name, 'actor':app.id, 'fingerprint': app.fp,
           'model': 'sources/model', 'np': 'sources/np' if app.np else None, 'session': 'session'}
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp) / 'work'
        if root:
            doc.update({k: source_doc[k] for k in ('model', 'np', 'session')})
            def ignore(directory, names):
                return {doc['session'], MANIFEST} if Path(directory) == root else set()
            shutil.copytree(root, stage, ignore=ignore)
        else:
            for source, key in [(app.model, 'model'), (app.np, 'np')]:
                if source:
                    shutil.copytree(source, stage / doc[key])
        if app.np:
            for resource, rel in [(app.preview_cutin,'cutin-project'),(app.preview_motion,'camera-motion.preview.bundle')]:
                target_resource = stage / doc['np'] / rel
                if resource and not target_resource.exists():
                    if resource.is_dir(): shutil.copytree(resource,target_resource)
                    else: shutil.copyfile(resource,target_resource)
        copy = Studio(stage / doc['model'], stage / doc['np'] if app.np else None,
                      stage / doc['session'], expected=app.fp)
        # Preserve the exact saved bytes when there are no unsaved edits, including older JSON formatting.
        original = app.output / 'draft.json'
        if original.is_file() and json.loads(original.read_bytes()) == draft:
            shutil.copyfile(original, copy.output / 'draft.json')
        else:
            copy.save(draft)
        for directory in ('checkpoints', 'repair-tasks'):
            if (app.output / directory).is_dir():
                shutil.copytree(app.output / directory, copy.output / directory)
        for filename in ('pose-bookmarks.sqlite3','review.sqlite3','motion.sqlite3'):
            db = app.output / filename
            if db.is_file():
                with closing(sqlite3.connect(db)) as src, closing(sqlite3.connect(copy.output / filename)) as dst:
                    src.backup(dst)
        (stage / MANIFEST).write_text(json.dumps(doc, ensure_ascii=False, indent=2), 'utf8')
        require(copy.draft() == draft, '作品草稿回读不一致')
        stage.rename(target)
    return {'path': str(target), 'name': name}


def recent_works(base, root=None):
    dbfile = base / 'recent-works.sqlite3'
    if root is None and not dbfile.exists():
        return []
    with closing(sqlite3.connect(dbfile)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS work (path TEXT PRIMARY KEY, name TEXT)')
        if root:
            work, *_ = work_paths(root)
            db.execute('INSERT OR REPLACE INTO work VALUES (?,?)',(str(root),work['name']))
            db.execute('DELETE FROM work WHERE rowid NOT IN (SELECT rowid FROM work ORDER BY rowid DESC LIMIT 12)')
        rows = db.execute('SELECT path,name FROM work ORDER BY rowid DESC').fetchall()
    recent=[]
    for path,name in rows:
        root=Path(path)
        if not (root/MANIFEST).is_file(): continue
        item={'path':path,'name':name}
        try:
            doc,_,_,session=work_paths(root)
            draft=session/doc['fingerprint'][:16]/'studio-v4-surface/draft.json'
            item.update(name=doc['name'],actor=doc.get('actor'),savedAt=draft.stat().st_mtime)
        except (OSError,ValueError,KeyError,TypeError):
            item['unavailable']=True
        recent.append(item)
    return recent


def draft_digest(draft):
    # Browsers serialize integral floats (including negative zero) as integers.
    def canonical(v):
        if isinstance(v, dict): return {k:canonical(x) for k,x in v.items()}
        if isinstance(v, list): return [canonical(x) for x in v]
        if isinstance(v, float) and v.is_integer(): return int(v)
        return v
    return hashlib.sha256(json.dumps(canonical(draft),sort_keys=True,ensure_ascii=False,separators=(',',':'),
                                     allow_nan=False).encode('utf8')).hexdigest()


def review_frames(app, draft, results=None, actor=None):
    path = app.output / 'review.sqlite3'
    if results is None and not path.is_file():
        return []
    digest = draft_digest(draft)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS frame (draft TEXT, actor TEXT, clip TEXT, time REAL, issues TEXT, PRIMARY KEY(draft,actor,clip,time))')
        if results is not None:
            for frame in results:
                db.execute('INSERT OR REPLACE INTO frame VALUES (?,?,?,?,?)',
                           (digest,frame['sha256'],frame['clip'],frame['time'],json.dumps(frame['issues'],ensure_ascii=False)))
        rows = db.execute('SELECT clip,time,actor,issues FROM frame WHERE draft=? AND (? IS NULL OR actor=?) ORDER BY clip,time',(digest,actor,actor))
        return [{'clip':clip,'time':time,'actorSHA256':sha,'issues':json.loads(issues)} for clip,time,sha,issues in rows]


def seam_scans(app, draft, scan=None):
    path = app.output / 'review.sqlite3'
    if scan is None and not path.exists(): return []
    digest=draft_digest(draft)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS seam (draft TEXT, clip TEXT, pair TEXT, data TEXT, PRIMARY KEY(draft,clip,pair))')
        if scan is not None:
            app.validate(draft)
            clip=scan['clip']
            require(clip in app.mapping['animations'] and isinstance(scan.get('worst'),list) and len(scan['worst'])<=8,'无效的接点检查结果')
            for row in scan['worst']:
                require(0<=row['time']<=app.mapping['animations'][clip]['duration'] and 0<=row['distance']<1e10,'接点时间或偏移无效')
            key = (digest,clip,draft_digest(scan['pair']))
            # A fresh editor scan can share an earlier native readback for the same draft and pins.
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT data FROM seam WHERE draft=? AND clip=? AND pair=?',key).fetchone()
            frame_key = lambda f: (f['actorSHA256'],f['clip'],f['time'])
            native = {frame_key(f):f for f in (json.loads(previous[0]).get('nativeFrames',[]) if previous else [])}
            for f in scan.get('nativeFrames',[]):
                verified = db.execute('SELECT 1 FROM frame WHERE draft=? AND actor=? AND clip=? AND time=?',
                                      (digest,*frame_key(f))).fetchone()
                require(verified,'接缝采样与当前草稿的候选包回读记录不符')
                native[frame_key(f)] = f
            if native: scan = {**scan,'nativeFrames':list(native.values())}
            db.execute('INSERT OR REPLACE INTO seam VALUES (?,?,?,?)',(*key,json.dumps(scan,ensure_ascii=False,allow_nan=False)))
        return [json.loads(s) for s, in db.execute('SELECT data FROM seam WHERE draft=? ORDER BY clip',(digest,))]


def checkpoint(app, data):
    folder = app.output / 'checkpoints'
    if 'draft' in data:
        name = data.get('name')
        require(isinstance(name, str) and 0 < len(name.strip()) <= 100, '请输入检查点名称（最多 100 字）')
        app.validate(data['draft'])
        folder.mkdir(exist_ok=True)
        key = uuid4().hex
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            entry = Path(tmp) / key
            entry.mkdir()
            (entry / 'name.txt').write_text(name.strip(), 'utf8')
            (entry / 'draft.json').write_text(json.dumps(data['draft'], ensure_ascii=False, allow_nan=False), 'utf8')
            entry.rename(folder / key)
    elif 'id' in data:
        key = data['id']
        require(isinstance(key, str) and len(key) == 32 and all(c in '0123456789abcdef' for c in key), '检查点编号错误')
        draft = json.loads((folder / key / 'draft.json').read_text('utf8'))
        app.validate(draft)
        return {'draft': draft}
    entries = sorted(folder.glob('*/name.txt'), key=lambda f: f.stat().st_mtime_ns, reverse=True)
    return {'items': [{'id': f.parent.name, 'name': f.read_text('utf8')} for f in entries]}

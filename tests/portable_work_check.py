"""Exercise the default web launcher, native folder picker and managed work from an extracted ZIP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request
from zipfile import ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zip',type=Path)
    parser.add_argument('work',type=Path,help='disposable copy of the 205420 shawl work')
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    with ZipFile(args.zip) as archive:
        assert archive.testzip() is None
        archive.extractall(out)
    home=out/'FGO-Battle-Editor'
    py=home/'runtime/python.exe'
    launcher=home/'app/launcher.py'
    env=dict(os.environ,TCL_LIBRARY=str(home/'runtime/tcl/tcl8.6'),TK_LIBRARY=str(home/'runtime/tcl/tk8.6'))
    picker=home/'app/editor/studio_picker.pyw'
    probe="import runpy,sys;from unittest.mock import patch;pick=runpy.run_path(sys.argv[1])['pick'];p=patch('tkinter.filedialog.askdirectory',return_value='');p.start();assert pick('parent')['cancelled'];p.stop()"
    subprocess.run([py,'-B','-X','utf8','-c',probe,picker],check=True,env=env,cwd=out)
    ready=out/'url.txt'
    with (out/'server.log').open('w') as log:
        proc=subprocess.Popen([py,'-B','-X','utf8',launcher,'--no-browser','--info-file',ready],cwd=out,stdout=log,stderr=log,env=env)
    try:
        deadline=time.monotonic()+45
        while not ready.is_file():
            assert proc.poll() is None and time.monotonic()<deadline, (out/'server.log').read_text('utf8')
            time.sleep(.1)
        url=ready.read_text('utf8')
        def fetch(url,body=None):
            req=urllib.request.Request(url)
            if body is not None:
                req.data=json.dumps(body).encode()
                req.add_header('Origin','/'.join(url.split('/')[:3]))
                req.add_header('Content-Type','application/json')
            with urllib.request.urlopen(req,timeout=90) as response: return response.read()
        assert '空白工作台' in fetch(url).decode()
        assert b'libraryDialog' in fetch(url) and fetch(url+'workbench.js')
        opened=json.loads(fetch(url+'project-open',{'model':str(args.work.resolve())}))['url']
        info=json.loads(fetch(opened+'info'))
        assert Path(info['editorPath']).resolve()==(home/'app/editor').resolve()
        assert info['work']['path']==str(args.work.resolve())
        draft=json.loads(fetch(opened+'draft'))
        raw=(Path(info['output'])/'draft.json').read_bytes()
        assert draft==json.loads(raw) and len(draft['props'])==23 and len(draft['marks'])==4
        assert all(fetch(opened+file) for file in ('app.js','repair.js','frame_parts.js','workspace.css','agent_workspace.js','agent-guide'))
        print('Extracted ZIP verified: web workbench, native picker cancel, 23 attachments, 4 marks; draft SHA-256',hashlib.sha256(raw).hexdigest())
    finally:
        if proc.poll() is None: subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True)
        proc.wait(timeout=20)


if __name__=='__main__':
    main()

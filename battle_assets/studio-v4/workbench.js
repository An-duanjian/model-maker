const $ = id => document.getElementById(id);
let mode = 'project',
  busy = false;
const paths = { project: '', bundle: '' };
function destination(agent){
  document.body.dataset.workspace=agent?'agent':'edit';
  const current=agent?'launchAgent':'launchEdit',other=agent?'launchEdit':'launchAgent';
  $(current).setAttribute('aria-current','page');$(other).removeAttribute('aria-current');
  $('destinationHint').textContent=agent?'打开后设置观察范围、导出观察包或审阅提案。':'打开后编辑角色造型、骨骼动作与演出。';
}
for(const [id,agent] of [['launchEdit',false],['launchAgent',true]]){
  $(id).onclick=()=>{if(!busy){history.replaceState(null,'',agent?'#agent':location.pathname+location.search);destination(agent);}};
}
destination(location.hash==='#agent');
window.addEventListener('hashchange',()=>destination(location.hash==='#agent'));
function status(text, error = false) {
  $('openStatus').textContent = text;
  $('openStatus').dataset.error = String(error);
}
async function api(route, body) {
  const response = await fetch(
    route,
    body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
      : {},
  );
  const value = await response.json();
  if (!response.ok) throw Error(value.error || '请求失败');
  return value;
}
function lock(value) {
  busy = value;
  $('localForm').setAttribute('aria-busy', String(value));
  document
    .querySelectorAll('.open-panel input, .open-panel button, #library, #recentWorks, .workspaceSwitch button')
    .forEach(el => (el.disabled = value));
}
function select(next) {
  if (busy) return;
  paths[mode] = $('modelPath').value;
  mode = next;
  $('modelPath').value = paths[mode];
  const project = mode === 'project';
  for (const [id, selected] of [
    ['projectMode', project],
    ['bundleMode', !project],
  ]) {
    $(id).setAttribute('aria-selected', String(selected));
    $(id).tabIndex = selected ? 0 : -1;
  }
  $('localForm').setAttribute('aria-labelledby', project ? 'projectMode' : 'bundleMode');
  $('modelLabel').textContent = project ? '作品或角色源工程' : '原始角色模型包文件';
  $('pathHelp').textContent = project
    ? '选择含 model-maker.project.json 的作品目录，或含 mapping.json 的角色源工程。'
    : '选择 FGO 原始角色 Unity 模型包（UnityFS）。导入会生成可编辑工程，不支持直接导入 PNG、Spine JSON 或宝具包。';
  $('modelPath').placeholder = project
    ? '选择文件夹，或粘贴完整路径'
    : '选择模型包文件，或粘贴完整路径';
  $('npGroup').hidden = !project;
  $('openProject').textContent = project ? '打开工程' : '导入并打开';
  status(project ? '可选配套宝具工程，也可仅打开角色。' : '首次导入需要转换资源，请保持页面打开。');
}
for (const [id, value] of [
  ['projectMode', 'project'],
  ['bundleMode', 'bundle'],
]) {
  $(id).onclick = () => select(value);
  $(id).onkeydown = e => {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const next =
        e.key === 'Home'
          ? 'project'
          : e.key === 'End'
            ? 'bundle'
            : mode === 'project'
              ? 'bundle'
              : 'project';
      select(next);
      $(next === 'project' ? 'projectMode' : 'bundleMode').focus();
    }
  };
}
$('withNp').onchange = () => {
  $('npFields').hidden = !$('withNp').checked;
};
async function choose(kind, field) {
  if (busy) return;
  lock(true);
  status(
    '请在系统选择窗口中选择' +
      (kind === 'bundle' ? '模型包文件' : '工程文件夹') +
      '；取消可返回工作台。',
  );
  try {
    const result = await api('project-choose', { kind });
    if (result.path) {
      $(field).value = result.path;
      status('已选择，可继续打开。');
    } else status('已取消选择，当前路径保持不变。');
  } catch (error) {
    status(error.message, true);
  } finally {
    lock(false);
    $(field).focus();
  }
}
$('chooseModel').onclick = () => choose(mode === 'bundle' ? 'bundle' : 'model', 'modelPath');
$('chooseNp').onclick = () => choose('np', 'npPath');
$('localForm').onsubmit = async e => {
  e.preventDefault();
  if (busy) return;
  const model = $('modelPath').value.trim(),
    np = mode === 'project' && $('withNp').checked ? $('npPath').value.trim() : '';
  if (!model || (mode === 'project' && $('withNp').checked && !np)) {
    status(!model ? '请先选择或粘贴角色路径。' : '请选择宝具工程，或取消同时打开。', true);
    (!model ? $('modelPath') : $('npPath')).focus();
    return;
  }
  lock(true);
  status(
    mode === 'bundle'
      ? '正在读取原始模型包并生成工程，完成后进入编辑器…'
      : '正在校验工程并打开编辑器…',
  );
  try {
    const result = await api('project-open', { mode, model, np });
    const next = new URL(result.url);
    if (next.protocol !== 'http:' || next.hostname !== '127.0.0.1')
      throw Error('无效的本地编辑器地址');
    next.hash = document.body.dataset.workspace==='agent'?'agent':'parts';
    location.assign(next.href);
  } catch (error) {
    status(error.message, true);
    lock(false);
  }
};
window.addEventListener('pageshow', event => {
  if (event.persisted) {
    lock(false);
    status('已返回工作台，可继续选择或打开模型。');
  }
});
api('workbench-info')
  .then(info => {
    $('outputPath').textContent = info.output;
    if (info.recent?.length) {
      $('recentWorks').replaceChildren(new Option('选择作品…',''),...info.recent.map(w => new Option(
        [w.name,w.actor && '角色 '+w.actor,w.savedAt && new Date(w.savedAt*1000).toLocaleString(),
          w.unavailable && '需要检查清单或草稿'].filter(Boolean).join(' · '),w.path)));
      $('recentGroup').hidden=false;
      $('recentWorks').onchange=()=>{
        if (!$('recentWorks').value || busy) return;
        select('project'); $('withNp').checked=false; $('npFields').hidden=true;
        $('modelPath').value=$('recentWorks').value; $('localForm').requestSubmit();
      };
    }
  })
  .catch(error => status('无法连接工作台：' + error.message, true));

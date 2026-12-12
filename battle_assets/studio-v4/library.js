const $ = id => document.getElementById('library' + id),
  status = t => {
    $('Status').textContent = t;
  };
const workbench = document.body.dataset.workbench === 'true';
let data = null,
  version = 0,
  opening = false,
  settings = null,
  linked = '',
  linkVersion = 0,
  linkBusy = false;
function refreshLinks() {
  const v = target(),
    on = $('WithScene').checked;
  $('Scene').hidden = !on;
  const key = on && v ? [data.region, data.home, v.id].join('|') : '';
  if (key === linked) return;
  linked = key;
  const version = ++linkVersion;
  linkBusy = !!key;
  for (const f of ['Camera', 'Sequence', 'Motion']) $(f).value = '';
  $('Candidates').replaceChildren();
  $('Evidence').textContent = key ? '读取同区服镜头候选…' : '';
  if (!key) return;
  api('library-deps', { region: data.region, home: data.home, id: v.id })
    .then(d => {
      if (version !== linkVersion) return;
      $('Camera').value = d.camera;
      $('Candidates').replaceChildren(
        ...d.sequences.map(s => new Option(s.id + ' · ' + s.label, s.id)),
      );
      $('Sequence').value = d.sequences.find(s => s.id === v.id)?.id || d.sequences[0]?.id || '';
      $('Evidence').textContent =
        d.cameraEvidence + '；宝具可选其他阶段或随机变体。Motion 不从 Camera 组号推断。';
    })
    .catch(e => {
      if (version === linkVersion) $('Evidence').textContent = e.message;
    })
    .finally(() => {
      if (version === linkVersion) {
        linkBusy = false;
        select();
      }
    });
}
$('WithScene').onchange = () => select();
async function api(path, body) {
  const r = await fetch(
    path,
    body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
      : {},
  );
  const v = await r.json();
  if (!r.ok) throw Error(v.error || r.statusText);
  return v;
}
function target() {
  return data?.rows.find(r => r.id === $('List').value);
}
function select() {
  const v = target();
  refreshLinks();
  $('Open').disabled = opening || linkBusy || !v;
  $('Open').textContent = $('WithScene').checked
    ? '准备所选镜头并打开'
    : v && !v.local
      ? '下载并打开'
      : '打开本地模型';
}
function filter() {
  const q = $('Query').value.trim().toLowerCase(),
    only = $('Local').checked,
    old = $('List').value,
    rows = (data?.rows || []).filter(
      r => (!only || r.local) && [r.id, r.name, r.search].join(' ').toLowerCase().includes(q),
    );
  $('List').replaceChildren(
    ...rows.map(
      r =>
        new Option(
          `${r.local ? '已下载' : '未下载'} · ${r.id} · ${r.name}${r.form ? '（形态候选）' : ''}`,
          r.id,
        ),
    ),
  );
  if (rows.some(r => r.id === old)) $('List').value = old;
  else if (rows.length) $('List').selectedIndex = 0;
  select();
  if (data)
    status(
      `${rows.length} 项匹配 / ${data.rows.length} 个模型资源，${data.localCount} 个已下载。${data.notes.join(' ')}`,
    );
}
async function load() {
  const my = ++version;
  const inputBefore = $('Home').value;
  data = null;
  filter();
  $('Link').hidden = true;
  status('读取本区服的本地清单…');
  try {
    const d = await api('library-catalog?id=' + encodeURIComponent($('Region').value));
    if (my !== version) return;
    data = d;
    if ($('Home').value===inputBefore) $('Home').value = d.home;
    filter();
  } catch (e) {
    if (my === version) status(e.message);
  }
}
async function showLibrary(scene) {
  const openingVersion=++version;
  const inputBefore=$('Home').value;
  $('Dialog').showModal();
  try {
    const savedSettings = await api('library-settings');
    if (openingVersion!==version || !$('Dialog').open) return;
    settings=savedSettings;
    if ($('Home').value === inputBefore) $('Home').value = settings.home;
    if (scene) {
      const meta = settings.currentModel ? settings : await api('info');
      $('Region').value = meta.currentRegion || meta.toolboxRegion || 'Bilibili';
      $('Query').value = meta.currentModel || meta.id;
      $('Local').checked = false;
      $('WithScene').checked = true;
    }
    await load();
  } catch (e) {
    status('需要支持模型库的编辑器版本：' + e.message);
  }
}
$('').onclick = () => showLibrary(false);
const currentScene = document.getElementById('currentScene');
if (currentScene) currentScene.onclick = () => showLibrary(true);
$('Close').onclick = () => $('Dialog').close();
$('Dialog').addEventListener('close',()=>{ version++; });
$('Dialog').addEventListener('cancel', e => {
  if (opening) e.preventDefault();
});
$('Region').onchange = $('Reload').onclick = load;
$('Query').oninput = $('Local').onchange = filter;
$('List').onchange = select;
$('Save').onclick = async () => {
  ++version;
  try {
    await api('library-settings', { home: $('Home').value.trim() });
    await load();
  } catch (e) {
    status(e.message);
  }
};
$('Open').onclick = async () => {
  const v = target();
  if (!v || opening) return;
  if ($('Home').value.trim() !== data.home) {
    status('请先保存修改后的 Toolbox 目录。');
    return;
  }
  const region = data.region,
    home = data.home,
    dependencies = Object.fromEntries(
      ['Camera', 'Sequence', 'Motion']
        .map(k => [k.toLowerCase(), $(k).value.trim()])
        .filter(([, v]) => v),
    );
  if (
    $('WithScene').checked &&
    ((!dependencies.camera && !dependencies.sequence) ||
      Object.values(dependencies).some(v => !/^\d{1,12}$/.test(v)))
  ) {
    status('请选择或输入有效的普通镜头组或宝具编号');
    return;
  }
  const request = { region, home, id: v.id, ...($('WithScene').checked ? { dependencies } : {}) };
  opening = true;
  let tab = null;
  try {
    tab = workbench ? null : window.open('about:blank', '_blank');
    if (tab) {
      tab.opener = null;
      tab.document.title = '正在准备角色模型';
      tab.document.body.textContent = v.local ? '正在准备本地模型…' : '正在调用 Toolbox 下载模型…';
    }
  } catch {
    tab = null;
  }
  const controls = [
    'Close',
    'Region',
    'Query',
    'Local',
    'Reload',
    'Save',
    'List',
    'Home',
    'Open',
    'WithScene',
    'Camera',
    'Sequence',
    'Motion',
  ];
  controls.forEach(k => ($(k).disabled = true));
  $('Link').hidden = true;
  status(
    request.dependencies
      ? '正在检查所选镜头，缺失时调用 Toolbox 下载并准备工程…'
      : v.local
        ? '正在校验本地模型、准备编辑工程…'
        : '正在调用 Toolbox 下载选中模型，随后校验并准备工程…',
  );
  try {
    const result = await api('library-open', request);
    v.local = true;
    data.localCount = data.rows.filter(x => x.local).length;
    filter();
    const next = new URL(result.url);
    if (next.protocol !== 'http:' || next.hostname !== '127.0.0.1')
      throw Error('无效的本地编辑器地址');
    next.hash = document.body.dataset.workspace==='agent'?'agent':request.dependencies?(request.dependencies.sequence?'np':'cam'):'parts';
    $('Link').href = next.href;
    $('Link').hidden = false;
    status(
      (result.downloaded ? 'Toolbox 下载及校验完成。' : '已复用本地缓存。') +
        ' 点击下方链接进入；原页面和未保存的编辑会保留。',
    );
    if (workbench) {
      location.assign(next.href);
    } else if (tab && !tab.closed) {
      tab.location.replace(next.href);
      status(
        (result.downloadedDependencies?.length
          ? '已下载 ' + result.downloadedDependencies.length + ' 个镜头相关资源。'
          : result.downloaded
            ? '下载完成。'
            : '已复用本地文件。') + ' 模型已在新页打开，原草稿保持不变。',
      );
    } else $('Link').focus();
  } catch (e) {
    if (tab && !tab.closed) tab.close();
    status(e.message);
  } finally {
    opening = false;
    controls.forEach(k => ($(k).disabled = false));
    select();
  }
};

$('List').ondblclick = () => {
  if (!$('Open').disabled) $('Open').click();
};
$('List').onkeydown = e => {
  if (e.key === 'Enter' && !$('Open').disabled) {
    e.preventDefault();
    $('Open').click();
  }
};
if (new URLSearchParams(location.search).get('library') === '1') $('').click();

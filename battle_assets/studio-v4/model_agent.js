// Parse a declarative file. No URLs, commands or arbitrary draft paths.
import { alphaContourMesh } from './part_author.js';

const schema = 'model-maker.proposal/v1';
const pngSignature = [137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82];
const object = x => x && typeof x === 'object' && !Array.isArray(x);

async function tracePNG(encoded) {
  if (typeof encoded !== 'string' || !encoded.length || encoded.length > 8_000_000)
    throw Error('单个提案 PNG 的 Base64 上限为 8 MB');
  const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
  if (bytes.length < 33 || pngSignature.some((b, i) => bytes[i] !== b))
    throw Error('提案素材必须是 PNG 原始字节的 Base64，不是 URL');
  const header = new DataView(bytes.buffer),
    w = header.getUint32(16),
    h = header.getUint32(20);
  if (!w || !h || w > 2048 || h > 2048) throw Error('提案中的 PNG 最大为 2048 × 2048');
  const image = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  try {
    if (image.width !== w || image.height !== h) throw Error('PNG 尺寸不一致');
    ctx.drawImage(image, 0, 0);
  } finally {
    image.close();
  }
  const pixels = ctx.getImageData(0, 0, w, h).data,
    alpha = new Uint8Array(w * h);
  for (let i = 0; i < alpha.length; ++i) alpha[i] = pixels[4 * i + 3];
  const { xy, uv, tr } = alphaContourMesh(alpha, w, h, 8, 'normal');
  return { png: canvas.toDataURL().split(',')[1], mesh: { xy, uv, tr }, canvas };
}

export async function decodeProposal(file, basis, current) {
  if (file.size > 20_000_000) throw Error('提案文件上限为 20 MB');
  const proposal = JSON.parse(await file.text());
  if (!object(proposal) || proposal.schema !== schema || proposal.project !== basis.draft.project)
    throw Error('提案格式或工程不匹配');
  if (typeof proposal.summary !== 'string' || proposal.summary.length > 1024)
    throw Error('提案说明无效');
  if (
    !Array.isArray(proposal.operations) ||
    !proposal.operations.length ||
    proposal.operations.length > 12
  )
    throw Error('每份提案限 1–12 项');
  if (
    proposal.operations.some(
      x => !object(x) || !['part.visibility', 'attachment.edit', 'attachment.add','mark.edit','action.key','action.chain','repair.apply'].includes(x.op),
    )
  )
    throw Error('提案含有不支持的建模操作');
  const additions = proposal.operations.filter(x => x.op === 'attachment.add');
  if (additions.length > 4 || additions.some(x => Object.hasOwn(x, 'mesh')))
    throw Error('最多新增 4 个 PNG，轮廓网格须由编辑器生成');
  const art = new Map();
  for (const [i, op] of proposal.operations.entries()) {
    current();
    if (op.op !== 'attachment.add') continue;
    const { png, mesh, canvas } = await tracePNG(op.png);
    op.png = png;
    op.mesh = mesh;
    art.set(i, canvas);
  }
  return { proposal, art };
}

export function materializeProposal(draft, proposal, art, result) {
  const next = { ...draft, hidden: { ...draft.hidden }, props: { ...draft.props },marks:{...draft.marks},keys:{...draft.keys} };
  for (const [part,edits] of Object.entries(result.marks || {})) next.marks[part]={...draft.marks[part],...edits};
  for (const [clip,channels] of Object.entries(result.keys || {})) next.keys[clip]={...draft.keys[clip],...channels};
  for (const [clip,channels] of Object.entries(result.motionKeys || {})) {
    if (Object.keys(channels).length) next.keys[clip]=channels;
    else delete next.keys[clip];
  }
  for (const p of result.patches || []) next[p.section]={...next[p.section],[p.part]:p.value};
  for (const [part, hidden] of Object.entries(result.hidden)) {
    if (hidden) next.hidden[part] = true;
    else delete next.hidden[part];
  }
  const fresh = Object.create(null);
  for (const change of result.changes) {
    if (!change.op.startsWith('attachment.')) continue;
    const { part, index } = change;
    let base = draft.props[part];
    if (change.op === 'attachment.add') {
      const source = proposal.operations[index];
      base = { ...source.mesh, png: source.png };
      fresh[part] = art.get(index);
    }
    next.props[part] = { ...base, ...result.props[part] };
  }
  return { next, fresh };
}

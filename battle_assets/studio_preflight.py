"""Structured diagnostics for the same checks used by save and export."""

from contextlib import contextmanager

from PIL.Image import DecompressionBombError

RULES = {
    'draft.project': (
        '草稿与当前工程不匹配',
        '请打开此草稿所属的工程，不要改工程指纹。',
    ),
    'draft.structure': ('草稿结构无效', '重新打开有效草稿，或撤销最近一次导入。'),
    'draft.empty': ('没有可导出的修改', '先应用至少一项编辑，再检查候选包。'),
    'part.hidden': ('部件移除设置无效', '取消该移除记录；只对可编辑原片操作。'),
    'part.locked': (
        '此原件只读',
        '撤销对原件的移除；如需遮盖，使用界面允许的专属隐藏方式。',
    ),
    'part.mask': (
        '锁定部件的隐藏贴图设置无效',
        '撤销无效的隐藏记录，回到对应部位重新检查。',
    ),
    'prop.limit': ('新增附件数量超限', '删减到 48 个以内。'),
    'prop.invalid': (
        '新增附件无效',
        '检查目标骨、透明 PNG、变换及网格索引；必要时重新导入。',
    ),
    'skin.limit': ('沿用蒙皮替换数量超限', '删减到 64 片以内。'),
    'skin.invalid': (
        '沿用蒙皮替换无效',
        '检查该片是否可替换；同一片不能同时移除、逐点修改和换肤。',
    ),
    'recolor.limit': ('专属颜色槽数量或格式无效', '每个草稿最多使用四个专属颜色槽。'),
    'recolor.invalid': ('专属颜色无效', '保持原尺寸和透明度，仅修改目标部件独占的 UV 区域。'),
    'mark.limit': ('表面部件数量超限', '删减到 8 个以内。'),
    'mark.invalid': ('表面部件无效', '检查底片、前层、定位、效果参数和 PNG 透明边界。'),
    'texture.locked': (
        '共享图集只读',
        '撤销对共享图集的直接编辑；能替换的部件请用专属 PNG。',
    ),
    'texture.invalid': ('贴图无效', '检查贴图是否属于此工程，PNG 尺寸是否与原图一致。'),
    'mesh.locked': ('顶点归属只读部件', '撤销该顶点编辑；不要解锁非平面原件。'),
    'mesh.invalid': (
        '网格或顶点坐标无效',
        '检查顶点编号和有限的 XYZ 坐标，或恢复该点。',
    ),
    'bone.locked': (
        '骨骼驱动只读部件',
        '撤销该通道的编辑；不要通过祖先骨绕开只读限制。',
    ),
    'bone.invalid': (
        '动作通道或关键帧无效',
        '检查动作、通道、关键帧时间、首尾约束及整条偏移限制。',
    ),
    'shot.invalid': (
        '演出镜头关键帧无效',
        '检查是否为可写关键帧，以及坐标或视野数值范围。',
    ),
    'event.invalid': (
        '宝具事件无效',
        '检查事件字段、触发时间、动画动作名或相机裁切范围。',
    ),
    'camera.invalid': (
        '普通机位无效',
        '检查机位是否属于当前工程，以及 XYZ 是否为有效数值。',
    ),
}


class DraftChecks:
    """Run in fail-fast mode for legacy routes, or collect issues scoped to project objects."""

    def __init__(self, collect=False):
        self.collect = collect
        self.issues = []
        self.omitted = 0

    @contextmanager
    def at(self, code, page=None, asset=None, **fields):
        if not self.collect:
            yield
            return
        try:
            yield
        except (
            ValueError,
            TypeError,
            LookupError,
            AttributeError,
            OSError,
            ArithmeticError,
            DecompressionBombError,
        ) as error:
            if len(self.issues) >= 100:
                self.omitted += 1
                return
            title, hint = RULES[code]
            self.issues.append(
                {
                    'code': code,
                    'title': title,
                    'message': str(error)[:400],
                    'hint': hint,
                    'target': (
                        {'mode': page, 'asset': asset, **fields}
                        if page and asset is not None
                        else None
                    ),
                }
            )

    @property
    def problem_count(self):
        return len(self.issues) + self.omitted

    def report(self):
        return {'ok': not self.issues, 'issues': self.issues, 'omitted': self.omitted}

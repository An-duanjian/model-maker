# Model Maker 中文说明

Model Maker 是 Windows 上的 FGO 战斗资源编辑器。它在本机预览和编辑角色、动作、部件与宝具镜头，生成供离线验证的 Unity 候选包，不覆盖源文件，也不会自动安装到游戏。角色工程中的 Spine JSON 和 PNG 是编辑中间格式，不是最终可用的游戏文件。

## 快速开始

1. 安装 **Python 3.13**，确认 `py -3.13 --version` 可用。仓库的 `deps/` 已包含编辑器所需的 Python 依赖，无需为启动另装 pip 包。建议使用较新的 Chrome 或 Edge。
2. 双击 [`可视化改模编辑器.cmd`](./可视化改模编辑器.cmd) 或 [`战斗资源工作台.cmd`](./战斗资源工作台.cmd)，进入空白工作台。无需预装样例或联网。
3. 在工作台选择「打开工程」或导入本地原版角色 Unity 包。角色工程应包含 `mapping.json`、`editable/` 和该工程对应的 `source/`；宝具工程为可选项，须与角色资源配套。也可配置外部 FGOAssetToolBox 后使用「模型库」。角色、宝具素材、Sequence 和镜头是不同资源，以编辑器检测到的工程归属为准。
4. 停在所需动作帧编辑。点击「保存草稿」或按 `Ctrl+S` 写入本机；`Ctrl+Z` / `Ctrl+Y` 撤销／重做。输出默认在 `改模输出/`。重新打开同一组角色及宝具工程时会读取匹配的草稿。

需要固定输入与输出路径时，可在 PowerShell 中启动指定工程。将示例参数换成自己的路径；只打开角色时删掉 `--np`，并加 `--model-only`：

```powershell
py -3.13 -B -X utf8 .\battle_assets\visual_studio.py --model '<角色工程>' --np '<宝具工程>' --output '<独立的输出目录>' --open
```

命令行资源转换与回读工具见 [`battle-assets.cmd`](./battle-assets.cmd)，运行 `./battle-assets.cmd -h` 查看子命令。

## 界面与能力

- **部件装配**：按骨骼或部位找原部件、全动作隐藏可支持的装饰、挂接新附件、沿用原蒙皮换 PNG。导入新的透明 PNG 时，可按 Alpha 轮廓自动建网格，提供自适应、标准、精确和简化档，处理孔洞与多个分离区域。导入已有附件或 `.fgopart` 时保留已有网格，除非主动选择重建。
- **贴图与网格**：对有写入权限的贴图、点位和投影面做局部修改。共享锁定图集与非平面原件的坐标、骨骼和权重仍受保护。受支持的专属颜色草稿只改变目标渲染槽指定 UV 区域的 RGB，保留原透明度、UV 和原对象；通过复制材质和纹理作用于目标槽，不解锁源图集。该路径用于同拓扑配色，不是多骨重绑或重拓扑。
- **骨骼动画**：姿势编辑、关键帧、曲线和时间轴，以及多键批量操作、镜像和跨动作复制。骨骼页左键编辑，中／右键取景，滚轮缩放；纯取景不修改草稿，也不写入游戏镜头。密集网格复用投影与渲染缓存；在编辑器网址的 `#mesh` 或 `#bone` 前加 `?perf=1`，可在开发者控制台读取 `window.studioPerf` 计数。
- **表面部件**：透明 PNG 印记沿用底片的蒙皮，可常显、做缩放呼吸或做透明度呼吸。效果可只用于所选动作，也可用于全部角色动作；有多套替换姿态时，分别为可支持的底片定位。透明度呼吸可保留固定节奏，或适配短动作时长；只有两帧的非循环动作只能表现淡入。不会自动改独立宝具特写或特效。
- **宝具与镜头**：加载配套资源后可检查宝具素材、Sequence 事件、演出镜头曲线和普通机位。调整编辑器的预览取景与改游戏镜头是两回事。

## 保存、预检与导出

- **草稿**保存可编辑状态，不是 Unity 包。草稿绑定输入工程指纹；完整备份时连同匹配的角色／宝具工程一起保存，避免仅剩 `draft.json` 无法重新打开。切换形态、区服或资源版本时不要直接套用旧草稿。
- **导出预检**检查草稿的约束、权限和格式。支持的问题可定位到部件、网格顶点、动作通道、关键帧或镜头对象。
- **导出候选包**写到新的目录，并对产物做离线回读；不会覆盖原版输入。通过回读不等于游戏内播放通过。安装、封装 Mod 和游戏内验证均是独立步骤。
- 角色原包、工作草稿、素材样例、候选输出和测试数据不随代码分发。`samples/`、`改模输出/` 和 `tests/.output/` 都不进入 Git。

## 脚本与 Agent

顶部「脚本 / Agent」可以下载当前编辑状态的只读观察 ZIP，包含角色预览、部件缩略图、可写规则和离线动作采样数据。下载不会保存草稿、不会导出候选包，也不会调用在线模型。快照仍含角色美术，是否提供给第三方由你决定。

导入提案后先查看逐项差异和同取景对照，由你点击确认。当前白名单只允许部件显隐、单骨附件的调整或新增；不能执行任意脚本或写回原始动作和骨骼。提案绑定观察快照，草稿或会话变化后需要重新生成。确认的整批操作可一步撤销。协议和只读 Python CLI 示例见 [脚本与 Agent 指南](./battle_assets/model_agent_guide.txt)。

## 开发与验证

`battle_assets/` 为 Python 后端和 Web 编辑器，`analysis/spine_bridge/` 为资源转入／写回层，`tests/` 为回归测试。下面的集成测试需要自备 205420 角色／宝具样例；配套脚本也会按说明读取可选的回归数据。`FGO_SAMPLES` 指向样例目录，`CHROME` 指向 Chrome 或 Chromium 可执行文件，`PLAYWRIGHT_CORE` 指向已安装的 `playwright-core` 模块目录。每次集成测试应使用全新的输出名。

```powershell
node tests/edit_transaction_unit.cjs
node tests/png_mesh_unit.cjs
py -3.13 -B -X utf8 tests/studio_recolor_check.py '<角色样例工程>'
py -3.13 -B -X utf8 tests/png_mesh_check.py battle_assets tests/.output/png-mesh-new
py -3.13 -B -X utf8 tests/mesh_preview_check.py battle_assets tests/.output/mesh-new --model '<密集角色工程>'
py -3.13 -B -X utf8 tests/preview_navigation_check.py battle_assets tests/.output/navigation-new
py -3.13 -B -X utf8 tests/preflight_check.py battle_assets tests/.output/preflight-new
py -3.13 -B -X utf8 tests/model_observe_check.py battle_assets tests/.output/observation-new
py -3.13 -B -X utf8 tests/model_agent_check.py battle_assets tests/.output/agent-new
```

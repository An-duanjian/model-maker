# 持久化、输出与离线工作台

## 当前草稿 → 可回退候选包

1. 先确认工程及形态。当前网页可能有未保存工作，不要拿磁盘上一份较旧的 `draft.json` 覆盖。`Ctrl+S` /「保存草稿」只保存当前工程。若报「草稿已有新版」，保留原标签的未存改动，另开当前工程比较，再决定合并；不盲目覆盖。大改前把已保存的草稿另存带版本号的备份。
2. 「导出候选包」按**当前页面编辑状态**构建，不替你保存草稿。样例默认新增项目内的 `改模输出/可视化编辑/<工程指纹前16位>/studio-v4-surface/build-…/`；Toolbox 独立工程通常在 `改模输出/可视化编辑/Toolbox资源库/草稿/<区服>/` 下按工程指纹保存。当前草稿在同一 `studio-v4-surface/draft.json`，不要去旧的 `studio-v4` 找。结果弹窗给出准确路径。无修改无法导出；只编辑角色时不应期待生成宝具包。
3. 看 `complete.json` 的实际输出而不猜目录。角色逻辑文件是 `Servants/<模型ID>`；宝具候选组可包含 `NoblePhantasm/<素材槽>`、`NoblePhantasm/Sequence/<序列槽>` 和有源包时的 `Servants/Camera/<镜头槽>`。有些组会连带写出字节不变的包，以校验报告的变化项决定使用哪些。按操作看 `removed-parts.validation.json`、`inherited-skins.validation.json`、`surface-marks.validation.json`、`hidden-textures.validation.json` 或宝具 `validation.json`；它们不一定同时存在。
4. 先证实导出物能回读，再核对变化范围。PNG 自动附件：核对新增 Mesh 的顶点数、索引与 UV，以及角色挂骨；孔洞要确认没有跨孔的三角面。锁定件隐藏：核对报告里的目标渲染器、私有网格和隐藏面数，其他部件不应变透明。换肤：选中材质指向哪张纹理，能否解出预期像素，UV、挂骨和图层是否正确；骨骼：原帧时间/绑定保持、采样值在预期范围；全动作印记：每个目标 AnimationClip 有且仅有本印记的目标绑定，原 `wait` 和非目标对象不被意外修改；镜头：核对 Sequence 键或 Camera FSM 常量确实写在正确资源。离线校验不等于游戏播放通过。

## 打成 FRep 包不等于安装

样例已验证 **FRep 国服 4.9.3 的角色模型**用 ZIP 内唯一成员 `Mod/Models/205420`，文件本体是无扩展名的 UnityFS；换角色须先确认其真实模型 ID。不要多套 `Mod` 目录，也别把图集 PNG 当整包放入 Models。角色路径不证明宝具 Sequence、Camera、其他模块版本也是同一路由。

仅在用户要求打包时，把**本次**候选文件写入新版本 ZIP；重新打开 ZIP，核对成员路径、CRC、解压文件 SHA-256 与候选一致，再给出回退包。已有 `analysis/frep493-pink-205420/` 脚本包含历史哈希和版本断言，可作案例，不是任意草稿的通用打包器。不应为了导出/教学自动部署、提权或改权限。若另行要求实机测试，先确认现有文件、版本及备份，按用户指定范围操作。在实战触发目标动作；将文件被访问、视觉呈现符合预期分别记录。一次文件读取不能说明某一张贴图已被正确绘制。

## 配套离线工具：需要完整工程、OBJ 或整段移植时再用

浏览器编辑不需要逐条跑 CLI。在项目文件夹下用 PowerShell 设置 `$tool = '.\battle-assets.cmd'`，用 `& $tool -h` 或 `& $tool <子命令> -h` 查精确参数。以下按实际位置参数排列，方括号表示可选；输出用新路径。`战斗资源工作台.cmd` 在当前版本同样启动可视编辑器；独立的旧式表单是 `battle_assets/gui.py`，不是一个新增浏览器页签。

- `resolve catalog svtId seqId`：从本地索引辨认逻辑资源；`actor-audit actor output`：生成贴图、材质、网格和骨引用清单。先确定资源归属再改。
- `model-export actor project [--root 根名]`：将角色包导成新工程；`model-build project edited output [--images 图片目录]`：从**对应工程**的已编辑 Spine JSON/PNG 写回原版 Unity 包；Spine JSON 只是中间格式。`editable/character.json` 不是 `.spine` 文件。若经过 Spine 外部编辑器再导出，先按工作区的 `E:/fgo/analysis/spine_bridge/README.md` 登记该工程自己的未编辑基线；完整的 Spine Bridge 不在本项目内。
- `mesh-export actor meshId output [--role actor或art]` / `mesh-build actor meshId obj output [--role actor或art]`：外部编辑 OBJ 并写回原顶点 XYZ。保持顶点、三角面顺序和绕序，以及坐标轴、尺度；不能重拓扑或改权重、UV，工具不重算法线。遵守用户要求保留的非平面原件。
- `clip-import actor donor targetId donorId output [--role actor或art]`：导入兼容的完整 Unity AnimationClip，要求 Unity 版本、绑定及顺序、时间窗口、元数据兼容；保留目标引用，不是 FBX 重定向。如果同时改网格和整段动作，后一操作的输入须接前一候选，而不是各从原包覆盖。
- `np-export art sequence project [--actor 角色包] [--camera 普通镜头包]`：从匹配素材与 Sequence 建宝具工程；`np-build project output [--edit 编辑清单] [--images 图片目录]`：按已支持字段写回，清单还可在同一组件内为兼容素材状态换片段。这里的 `--edit` 是宝具 `edit.json`，不是可视化 `draft.json`。
- `np-import-pair project art sequence output`：导入已做好的**同目标槽**整套素材/Sequence；校验内部包名、目标、脚本等，不自动重映射异槽骨架、音频或公共特效，也不是运行时可达性保证。

## 遇到问题先对症

- 看不全人物：在部件页点「显示全身」；某一帧选中片收起，换时间或动作再看。灰掉或空的页签先清筛选、核对是否加载对应宝具/镜头工程。
- 贴图不让写：核对整图的宽高和共享锁定；局部试「沿用原蒙皮换 PNG」。附件/蒙皮 PNG 最大边 4096；印记另有更小尺寸及透明边界要求。
- 印记不变色：先核对范围或动作时刻，再查私有材质、贴图指针、曲线属性和对象路径；不要看到黑色就认定贴图漏包。若只想给角色动作加效果，不改独立宝具特写图集。
- 有新文件却看不到效果：先区分草稿 / 候选 / ZIP / 实际部署文件，再比对目标形态、文件哈希和实战动作；不要递归改整个 Mod 目录权限。

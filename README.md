# FGO 战斗资源改模工具

离线编辑 FGO **原版战斗资源**（Unity 包）：角色模型的贴图、网格、骨骼动画和部件，以及宝具素材、Sequence 事件和镜头。每次导出都生成新的候选 Unity 包并回读校验，原包不变；不连接设备，不修改游戏、APK 或 mod 目录。

Spine JSON/PNG 只是编辑时的中间格式：工具先把角色包转成可编辑的工程，编辑后再写回原版 Unity 包。

## 使用

需要 Python 3.13（`py -3.13`）。依赖库已放在 `deps/`，不需要 pip。

- `可视化改模编辑器.cmd`：浏览器里的可视化编辑器。用法见 [可视化编辑说明](battle_assets/可视化编辑说明.md)。
- `选择其他角色工程.cmd`：选择角色工程和宝具工程后打开编辑器。
- `批量转换与校验.cmd`：旧式表单，调用命令行工具。见 [使用说明](battle_assets/使用说明.md)。
- `battle-assets.cmd`：命令行工具，`battle-assets.cmd -h` 查看子命令。
- 完整操作手册：[FGO 战斗美术编辑器](skills/fgo-battle-editor/SKILL.md)。

编辑结果和草稿写到项目内的 `改模输出/`。

### 不在项目内的东西

- **205420 样例工程**（约 105 MB）没有复制进来。本机样例在 `E:\fgo\analysis\battle-asset-contract`。把它复制到项目的 `samples/`，或设置环境变量 `FGO_SAMPLES` 指向它，编辑器才会默认打开样例；否则先选择角色工程。
- **FGOAssetToolBox** 是可选的外部程序。第一次使用「模型库」时填写它的安装目录（本机是 `E:\fgo\FGOAssetToolBox`）。

`改模输出/` 和 `samples/` 不进 git。

## 目录

| 目录 | 内容 |
| --- | --- |
| `battle_assets/` | 编辑器、命令行工具和说明 |
| `analysis/` | 从 `E:\fgo\analysis` 复制的 spine_bridge 和资源清单解析，改动见 [analysis/README.md](analysis/README.md) |
| `deps/` | Python 3.13 用的第三方库，版本见 [requirements.txt](requirements.txt) |
| `skills/` | 操作手册 |
| `portable-release/` | 便携版 ZIP 的打包脚本和用户说明 |
| `tests/` | 回归测试 |

## 便携版

```powershell
py -3.13 -B portable-release\build_portable.py <新的空目录>
py -3.13 -B tests\portable_check.py <新的空目录>\FGO-Battle-Editor-win-x64.zip
```

第一行打包出不需要安装 Python 的 Windows x64 ZIP，第二行解压到临时目录，只用包内的 Python 打开、保存、导出并回读一次。

## 测试

修改代码后，用 `tests/golden_master.py` 对比修改前后的全部输出（包括每个候选包的 SHA-256），用 `tests/browser_check.py` 对比编辑器截图。用法见两个文件开头的说明。

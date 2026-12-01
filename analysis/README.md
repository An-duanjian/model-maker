# analysis

battle_assets 用到的两个库，2026-12-01 从 `E:\fgo\analysis` 复制而来，让本项目不再依赖那个文件夹。

- `spine_bridge/`：Unity 包与 Spine 工程互转。只复制了 battle_assets 和便携版用到的 10 个模块（没有 `cli`、`verify`、`generic_verify`、`accessory`、`workspace`）。
- `scripts/fgo_asset_index.py`：Toolbox 资源清单解析，供 `battle_assets.py resolve` 使用。

相对原文件的改动（与便携版打包时做的改动相同）：

- 删除了各模块里把 `E:\fgo\analysis\unity-deps`、`analysis\scripts` 加进 `sys.path` 的行；依赖库由 `battle_assets/contract.py` 从本项目的 `deps/` 加载。
- `project.export_project` 必须传入角色包（`source`），不再到 `E:\fgo\FGOAssetToolBox` 等位置找默认模型。
- `export_project` 不再在导出的工程里生成 `写回.ps1`、`登记基线.ps1`、`导出JSON.ps1` 和 `使用说明.md`。这些脚本调用 `E:\fgo\analysis\scripts` 里的程序；写回请用 `battle_assets.py model-build` 或 `批量转换与校验.cmd`。

同步上游新版本时，先用新文件覆盖，再重做上面的改动。

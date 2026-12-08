# Amadeus QQ 角色记忆 Alpha

这个源码预览演示角色如何记住自己形成过的判断，如何因具体反例改主意，以及什么时候该放下已经失去依据的说法。

## 运行本地演示

使用 Python 3.12 和 uv，在源码根目录执行以下命令。

```powershell
uv sync --locked --extra dev --no-install-project
uv run --locked --no-sync python -X utf8 tools/run_qq_memory_alpha.py
```

演示直接从源码运行，使用虚构私聊、模拟的模型回复和临时 SQLite 数据库。联网步骤限于安装依赖，演示需要系统允许本机回环连接。

## 演示结果

- 当一条具体反例改变适用条件时，角色可以修正已有判断。单纯表示不同意时，原判断仍可保留。
- 旧资料被撤回后，角色可以保留有新依据的判断。换游戏、换一种说法，也能找到相关的那段经验。
- 从备份恢复后，仍可找回判断、原文依据和形成日期。缺少可核实的项目起点时，恢复会跳过相关项目阅读。
- 当支撑判断的最后一份资料在生成回复期间被撤回时，这次回复会取消。

测试针对记忆检索、记录变更和备份恢复。使用真实账号时，请按 QQ 部署说明配置自己的协议端和模型。[QQ 安装与启动](qq-deployment.md)

## 验证 QQ 控制台

安装 Node.js 22 或更新版本后，在源码根目录运行以下命令。

```powershell
node --test examples/qq-memory-console/test_qq_backup_console.mjs examples/qq-memory-console/test_qq_episodes_console.mjs examples/qq-memory-console/test_qq_reflection_console.mjs
uv run --locked --no-sync python -X utf8 -m pytest -q tests/test_qq_memory_console_preview.py
```

第一条命令检查面板、情景记忆、反思和备份入口。第二条命令在本机临时启动面板网关和 Amadeus 的 QQ API，用虚构会话验证面板能读到角色项目、找到备份并跑完空白资料库的恢复演练。两条命令都使用测试数据。

## 授权

这是基于 Amadeus 的社区预览，于 2026 年 12 月 8 日整理。它加入了 QQ 角色记忆和备份恢复演示。随源码保留 Amadeus 的 AGPL-3.0 许可证、版权信息和第三方声明。真实聊天、账号配置、备份和角色媒体由使用者自行保管。

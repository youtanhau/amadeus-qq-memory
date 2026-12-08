# 在 Windows 上接入自己的 QQ

这个入口运行 Amadeus 的 QQ 后台和控制台，并连接本机的 OneBot v11 服务。上线前需要准备一个机器人 QQ、一个用于私聊测试的日常 QQ，以及 OpenAI 兼容接口或 DeepSeek 的模型配置。

## 安装

准备 Python 3.12、uv 和 Node.js 22 或更新版本。解压仓库后，在源码目录打开 PowerShell。

```powershell
uv sync --locked --no-install-project
npm ci --ignore-scripts --prefix examples/qq-memory-console
```

## 配置模型和 QQ

在源码根目录创建或编辑 `.env`。以下是最小 OpenAI 配置示例。

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=<你的 API Key>
OPENAI_MODEL_NAME=<支持结构化输出的模型名>
```

使用 DeepSeek 时将 `LLM_PROVIDER` 改为 `deepseek`，并填写 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_MODEL_NAME`。使用兼容接口时在同一文件填写相应的 `OPENAI_BASE_URL` 或 `DEEPSEEK_BASE_URL`。可通过 `AMADEUS_CHARACTER_ID` 选择自己已安装的人物卡。对话及用于回答的记忆会按上游配置提交给所选模型。

把下面两个示例号码替换为你的机器人 QQ 和日常 QQ，再执行一次配置命令。可以重复传入 `--friend` 加入其他好友。

```powershell
uv run --locked --no-sync python -X utf8 -m tools.qq_memory setup --bot 987654321 --friend 123456789
```

配置保存在 `runtime/qq-channel/config.json`。首次配置开启白名单私聊，群聊保持关闭。

使用兼容 OneBot v11 的协议端登录机器人 QQ。以 NapCat 的网络配置为例，在本机启用以下两个服务，并将两者的 Token 都设为本地配置中的 `onebot_token`。

| NapCat 网络类型 | 地址 | 用途 |
| --- | --- | --- |
| HTTP 服务端 | `127.0.0.1:3000` | 查询账号和发送回复 |
| WebSocket 服务端 | `127.0.0.1:3001` | 接收 QQ 事件，消息格式选择数组 |

如果现有端口不同，初次执行 `setup` 时可指定 `--onebot-http-port` 和 `--onebot-ws-port`。Amadeus QQ 后台和控制台分别默认使用本机端口 18177、18182，可以在初次配置时通过 `--backend-port` 和 `--console-port` 调整。[NapCat 官方网络配置说明](https://napneko.pages.dev/config/basic)

## 启动和验收

```powershell
uv run --locked --no-sync python -X utf8 -m tools.qq_memory check
uv run --locked --no-sync python -X utf8 -m tools.qq_memory start
```

`check` 核对模型配置、依赖和 OneBot HTTP 返回的机器人账号。完成初次配置后也可以双击 `Start-QQ.cmd`。在浏览器打开 [本机 QQ 控制台](http://127.0.0.1:18182)，看到机器人账号正确、QQ 和后台都已就绪后，用白名单中的日常 QQ 私聊机器人。

在控制台的情景记忆和反思页面按需启用记忆。使用 `Ctrl+C` 关闭启动窗口里的后台和网关。聊天、记忆和备份位于 `runtime/qq-channel` 中，模型密钥保存在 `.env`。迁移资料时在控制台创建备份。

开发验收使用虚构账号、模拟 OneBot 服务和本机模拟模型。真实 QQ 登录、所选模型连接和私聊发送需在各自环境完成。

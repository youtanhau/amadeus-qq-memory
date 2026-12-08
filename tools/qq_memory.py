"""Configure and run the standalone Amadeus QQ memory host."""

import argparse
import asyncio
from contextlib import suppress
from functools import partial
import json
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "runtime" / "qq-channel" / "config.json"
CONSOLE = ROOT / "examples" / "qq-memory-console"
PORTS = {"backend_port": 18177, "console_port": 18182, "onebot_http_port": 3000, "onebot_ws_port": 3001}


def validate_ports(config):
    ports = [config.get(key) for key in PORTS]
    if any(type(port) is not int or not 1 <= port <= 65535 for port in ports):
        raise ValueError("端口必须是 1 至 65535 之间的整数")
    backend, console, onebot_http, onebot_ws = ports
    if backend == console or {backend, console} & {onebot_http, onebot_ws}:
        raise ValueError("Amadeus API 和控制台需要各用一个空闲端口")


def deployment_config(path):
    from server.qq_channel import read_config

    config = read_config(path)
    bot = config.get("expected_bot_id", "")
    if not isinstance(bot, str) or not re.fullmatch(r"[1-9][0-9]{4,11}", bot) or bot in config["allowed_users"]:
        raise ValueError("请填写机器人 QQ，并将机器人自身移出好友白名单")
    tokens = [config.get(key) for key in ("token", "console_token", "onebot_token")]
    if any(not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token) for token in tokens):
        raise ValueError("QQ 通道令牌缺失或格式无效，请核对本地配置")
    validate_ports(config)
    return config


def initialize(path, bot, friends, ports):
    if not 1 <= len(friends) <= 20 or len(set(friends)) != len(friends):
        raise ValueError("好友白名单需要包含 1 至 20 个不同的 QQ 号")
    if any(not re.fullmatch(r"[1-9][0-9]{4,11}", uid) for uid in [bot, *friends]) or bot in friends:
        raise ValueError("机器人和好友必须使用不同的有效 QQ 号")
    validate_ports(ports)
    path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "enabled": True, "expected_bot_id": bot, "allowed_users": friends, "group_enabled": False,
        "token": secrets.token_hex(32), "console_token": secrets.token_hex(32), "onebot_token": secrets.token_hex(32),
        "receive_images": False, "send_stickers": False, "receive_voice": False, "voice_reply": "never",
        "web_search": False, "auto_web": False, "auto_collect_stickers": False, **ports,
    }
    with path.open("x", encoding="utf-8") as output:
        json.dump(config, output, ensure_ascii=False, indent=2)
        output.write("\n")


def model_settings():
    from config import settings
    from llm.client import configured_message_model

    provider = settings.LLM_PROVIDER
    api_keys = {"openai": settings.OPENAI_API_KEY, "deepseek": settings.DEEPSEEK_API_KEY}
    if provider not in api_keys:
        raise ValueError("QQ 部署入口支持 LLM_PROVIDER=openai 或 deepseek")
    if not api_keys[provider].strip() or api_keys[provider].startswith("<"):
        raise ValueError("请在项目根目录的 .env 中配置所选模型的 API Key")
    return provider, configured_message_model(provider)


def check_onebot(config):
    import httpx

    endpoint = f"http://127.0.0.1:{config['onebot_http_port']}/get_login_info"
    try:
        response = httpx.post(endpoint, headers={"Authorization": "Bearer " + config["onebot_token"]},
                              json={}, timeout=5, trust_env=False)
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ValueError("OneBot HTTP 无法读取登录信息，请核对登录状态、端口和 Token") from error
    identity = result.get("data") if isinstance(result, dict) else None
    if not isinstance(identity, dict) or str(identity.get("user_id", "")) != config["expected_bot_id"]:
        raise ValueError("OneBot 登录账号与本地配置中的机器人 QQ 不一致")


def application(path, query=None):
    from fastapi import FastAPI
    from llm.character_prompts import active_ui_identity
    from llm.prompts import get_system_prompt
    from core.personal_memory import PersonalMemoryStore
    from server.chat_stickers import StickerStore
    from server.qq_channel import QQChatChannel, QQTurnStore, qq_model_query, qq_reference, read_config, register_qq_routes
    from server.qq_media import QQMedia

    root = path.parent
    memory = PersonalMemoryStore(root / "personal-memory.sqlite3")
    store = QQTurnStore(root / "history.sqlite3")

    def persona(role):
        return get_system_prompt("base", character_id=role, prefer_persona_language=True)

    channel = QQChatChannel(store, active=active_ui_identity, persona=persona,
                            reference=partial(qq_reference, memory_store=memory), query=query or qq_model_query,
                            media=QQMedia(stickers=StickerStore(root / "stickers")),
                            config_provider=lambda: read_config(path))
    app = FastAPI(title="Amadeus QQ Memory")
    register_qq_routes(app, ready=lambda: True, active=active_ui_identity, persona=persona,
                       config_path=path, channel=channel, memory=memory)
    return app


def node_executable():
    node = shutil.which("node")
    if not node:
        raise ValueError("请先安装 Node.js 22 或更新版本")
    version = subprocess.check_output([node, "--version"], text=True).strip()
    if not re.match(r"^v[0-9]+\.", version) or int(version.split(".", 1)[0][1:]) < 22:
        raise ValueError("请先安装 Node.js 22 或更新版本")
    if not (CONSOLE / "node_modules/ws/package.json").is_file():
        raise ValueError("请先执行 npm ci --prefix examples/qq-memory-console")
    return node


async def start(path, config, node):
    import uvicorn

    app = application(path)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=config["backend_port"], access_log=False))
    with socket.create_server(("127.0.0.1", config["backend_port"])) as listener:
        gateway = await asyncio.create_subprocess_exec(node, str(CONSOLE / "qq_gateway.mjs"), str(path), cwd=ROOT)
        backend_task = asyncio.create_task(server.serve(sockets=[listener]))
        gateway_task = asyncio.create_task(gateway.wait())
        try:
            done, _ = await asyncio.wait((backend_task, gateway_task), return_when=asyncio.FIRST_COMPLETED)
            if backend_task in done:
                await backend_task
            elif not server.should_exit:
                raise ValueError(f"QQ 网关已退出，退出码 {gateway_task.result()}。请检查上方日志")
        finally:
            server.should_exit = True
            if gateway.returncode is None:
                with suppress(ProcessLookupError):
                    gateway.terminate()
            try:
                await asyncio.wait_for(asyncio.shield(gateway_task), timeout=5)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    gateway.kill()
                await gateway_task
            await backend_task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("setup", help="创建本地 QQ 配置")
    setup.add_argument("--bot", required=True, help="机器人 QQ 号")
    setup.add_argument("--friend", action="append", required=True, help="允许私聊的 QQ 号，可多次填写")
    for field, default in PORTS.items():
        setup.add_argument("--" + field.replace("_", "-"), type=int, default=default)
    actions.add_parser("check", help="检查模型配置和 OneBot 登录账号")
    actions.add_parser("start", help="启动 QQ API 和控制台")
    args = parser.parse_args()
    path = args.config.resolve()
    try:
        if args.action == "setup":
            initialize(path, args.bot, args.friend, {key: getattr(args, key) for key in PORTS})
            print(f"已创建本地配置 {path}")
            return 0
        config = deployment_config(path)
        provider, model = model_settings()
        print(f"模型配置 {provider} / {model}", flush=True)
        if args.action == "check":
            node_executable()
            check_onebot(config)
            print("OneBot HTTP 已确认机器人账号。启动后在面板查看 WebSocket 连接。")
        else:
            asyncio.run(start(path, config, node_executable()))
        return 0
    except FileExistsError:
        print(f"配置已存在 {path}")
    except FileNotFoundError:
        print(f"缺少本地配置 {path}。请先运行 setup")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"QQ 部署检查失败 {error}")
    except KeyboardInterrupt:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

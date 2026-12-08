"""Check the real deployment path with an isolated OneBot server and model double."""

import asyncio
import json
import socket
import sqlite3
import time
from unittest.mock import AsyncMock

from fastapi import FastAPI, Request, WebSocket
import httpx
import pytest
import uvicorn

from tools import qq_memory


BOT, FRIEND, OTHER = "987654321", "123456789", "555555555"
REPLY = "我记得我们上次是这样讨论的。"


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        return listener.getsockname()[1]


async def wait_for(check):
    async with asyncio.timeout(20):
        while True:
            result = await check()
            if result:
                return result
            await asyncio.sleep(0.05)


@pytest.mark.skipif(not (qq_memory.CONSOLE / "node_modules/ws/package.json").is_file(),
                    reason="install the locked QQ gateway dependency first")
def test_deployment_routes_only_the_bound_bot_and_saves_the_real_receipt(tmp_path, monkeypatch):
    config_path = tmp_path / "settings" / "config.json"
    received = []
    events = asyncio.Queue()
    fake = FastAPI()
    signed_in = OTHER
    with socket.create_server(("127.0.0.1", 0)) as onebot:
        onebot_port = onebot.getsockname()[1]
        ports = {"backend_port": free_port(), "console_port": free_port(),
                 "onebot_http_port": onebot_port, "onebot_ws_port": onebot_port}
        qq_memory.initialize(config_path, BOT, [FRIEND], ports)
        initial_bytes = config_path.read_bytes()
        with pytest.raises(FileExistsError):
            qq_memory.initialize(config_path, OTHER, [FRIEND], ports)
        assert config_path.read_bytes() == initial_bytes
        config = qq_memory.deployment_config(config_path)
        bearer = "Bearer " + config["onebot_token"]

        @fake.websocket("/")
        async def incoming(websocket: WebSocket):
            assert websocket.headers.get("authorization") == bearer
            await websocket.accept()
            for _ in range(3):
                await websocket.send_json(await events.get())
            await websocket.receive()

        @fake.post("/get_login_info")
        async def login(request: Request):
            assert request.headers.get("authorization") == bearer
            return {"status": "ok", "retcode": 0, "data": {"user_id": int(signed_in), "nickname": "试用角色"}}

        @fake.post("/send_private_msg")
        async def send_message(request: Request):
            assert request.headers.get("authorization") == bearer
            received.append(await request.json())
            return {"status": "ok", "retcode": 0, "data": {"message_id": 701}}

        def response(_messages, *, response_schema, **_options):
            return json.dumps({**dict.fromkeys(response_schema["required"]),
                               "say": REPLY, "translation": REPLY}, ensure_ascii=False)

        model = AsyncMock(side_effect=response)
        build = qq_memory.application
        monkeypatch.setattr(qq_memory, "application", lambda path: build(path, query=model))

        async def exercise():
            nonlocal signed_in
            protocol = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=onebot_port,
                                                     lifespan="off", log_level="error", access_log=False))
            protocol_task = asyncio.create_task(protocol.serve(sockets=[onebot]))
            launch_task = None
            try:
                async def protocol_ready():
                    if protocol_task.done():
                        protocol_task.result()
                        pytest.fail("Mock OneBot exited during startup")
                    return protocol.started

                await wait_for(protocol_ready)
                with pytest.raises(ValueError, match="账号与本地配置"):
                    await asyncio.to_thread(qq_memory.check_onebot, config)
                signed_in = BOT
                await asyncio.to_thread(qq_memory.check_onebot, config)
                launch_task = asyncio.create_task(qq_memory.start(config_path, config, qq_memory.node_executable()))
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{ports['console_port']}",
                                             trust_env=False) as browser:
                    async def linked():
                        if launch_task.done():
                            launch_task.result()
                            pytest.fail("Deployment exited during startup")
                        try:
                            health = (await browser.get("/health")).json()
                        except httpx.ConnectError:
                            return False
                        return health.get("backendReady") and health.get("qqConnectionState") == "ready"

                    await wait_for(linked)
                    for mid, bot, sender in (("100", OTHER, FRIEND), ("101", BOT, OTHER), ("102", BOT, FRIEND)):
                        await events.put({
                            "post_type": "message", "message_type": "private", "sub_type": "friend",
                            "message_id": mid, "self_id": bot, "user_id": sender, "time": int(time.time()),
                            "message": [{"type": "text", "data": {"text": "你之前记得什么？"}}],
                        })

                    async def receipt():
                        with sqlite3.connect(config_path.parent / "history.sqlite3") as database:
                            return database.execute("""SELECT message_id, sent_message_id FROM qq_turns
                                                       WHERE state='sent'""").fetchone()

                    assert await wait_for(receipt) == ("102", "701")
                    assert len(received) == 1 and str(received[0]["user_id"]) == FRIEND
                    assert [part["data"]["text"] for part in received[0]["message"] if part["type"] == "text"] == [REPLY]
                    assert model.await_count == 1
            finally:
                if launch_task is not None:
                    launch_task.cancel()
                    await asyncio.gather(launch_task, return_exceptions=True)
                protocol.should_exit = True
                await protocol_task

        asyncio.run(exercise())

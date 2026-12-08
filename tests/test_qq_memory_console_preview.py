"""Exercise the release-candidate console and the real API on temporary loopback servers."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess

from fastapi import FastAPI
import pytest
import uvicorn

from core.personal_memory import PersonalMemoryStore
from server.qq_backup_center import QQBackupCenter
from server.qq_channel import register_qq_routes
from test_qq_character_projects import EPISODE_SCOPE, deliver, prepare, propose, say


CONSOLE_CHECK = Path(__file__).resolve().parents[1] / "examples/qq-memory-console/check-backend.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="the QQ console preview requires Node.js")
def test_qq_memory_console_through_the_backend(tmp_path):
    private, ledger, model, config, clock, _ = prepare(tmp_path)
    _, bot, peer, role = EPISODE_SCOPE
    opened = say(private, model, config, clock, "100", proposal=propose())
    deliver(ledger, opened, clock)
    question = "你给新手的建议是什么？"
    decision = "我把那份练习整理好了。"
    result = "先看清收势，再找机会反击。"
    finished = say(private, model, config, clock, "101", text=question, words=decision + result,
                   proposal=propose("finish", source_quote=question, own_words=decision,
                                    progress="整理出一条练习建议。", result_excerpt=result))
    deliver(ledger, finished, clock, receipt="1101")

    config.update(token=secrets.token_hex(32), console_token=secrets.token_hex(32))
    config_path = tmp_path / "console-config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    cards = tmp_path / "characters"
    cards.mkdir()
    memory = PersonalMemoryStore(tmp_path / "personal-memory.sqlite3")
    backup = QQBackupCenter(private, config_path, cards=cards, shared_memory=memory.path)
    saved = backup.create(secrets.token_hex(16))

    app = FastAPI()
    register_qq_routes(app, ready=lambda: True, active=private.active, persona=private.persona,
                       config_path=config_path, channel=private, memory=memory)

    async def verify_console():
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                                   lifespan="off", ws="none", access_log=False))
            running = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if running.done():
                            running.result()
                            pytest.fail("The temporary QQ backend exited during startup")
                        await asyncio.sleep(0.01)
                process = await asyncio.to_thread(
                    subprocess.run,
                    ["node", str(CONSOLE_CHECK), f"http://127.0.0.1:{port}", bot, peer, role, saved["id"]],
                    env={**os.environ, "QQ_MEMORY_DEMO_TOKEN": config["console_token"]},
                    capture_output=True, text=True, encoding="utf-8", timeout=35, check=False,
                )
                assert process.returncode == 0, process.stdout + process.stderr
            finally:
                server.should_exit = True
                await running

    asyncio.run(verify_console())

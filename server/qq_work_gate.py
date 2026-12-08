"""Serialize each QQ conversation and reserve exclusive access for maintenance."""

import asyncio
from contextlib import asynccontextmanager


async def run_while_idle(interrupted, request):
    """Cancel an in-flight background request when a newer conversation takes over."""
    running = asyncio.create_task(request)
    notice = asyncio.create_task(interrupted.wait())
    try:
        finished, _ = await asyncio.wait((running, notice), return_when=asyncio.FIRST_COMPLETED)
        if notice in finished or interrupted.is_set():
            return None
        return await running
    finally:
        for task in (running, notice):
            if not task.done():
                task.cancel()
        await asyncio.gather(running, notice, return_exceptions=True)


class QQWorkGate:
    dialogue_limit = 2
    background_limit = 2

    def __init__(self):
        self._dialogues = set()
        self._background = set()
        self._idle_work = None
        self._exclusive = False
        self._waiting_exclusive = 0
        self._changed = asyncio.Event()

    def locked(self):
        return self._exclusive or bool(self._dialogues or self._background) or self._idle_work is not None

    def _notify(self):
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def acquire(self):
        self._waiting_exclusive += 1
        try:
            while self.locked():
                await self._changed.wait()
            self._exclusive = True
            return True
        finally:
            self._waiting_exclusive -= 1
            if not self._exclusive:
                self._notify()

    def release(self):
        if not self._exclusive:
            raise RuntimeError('QQ exclusive work is not locked')
        self._exclusive = False
        self._notify()

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, *exc):
        self.release()

    @asynccontextmanager
    async def idle_opportunity(self):
        """Admit one interruptible job only while idle, without holding up dialogue."""
        if self.locked() or self._waiting_exclusive:
            yield None
            return
        interrupted = self._idle_work = asyncio.Event()
        try:
            yield interrupted
        finally:
            self._idle_work = None
            self._notify()

    def interrupt_idle(self):
        if self._idle_work is not None:
            self._idle_work.set()

    @asynccontextmanager
    async def dialogue(self, scope):
        while (self._exclusive or self._waiting_exclusive or scope in self._dialogues
               or len(self._dialogues) >= self.dialogue_limit):
            await self._changed.wait()
        self._dialogues.add(scope)
        detached = False
        background_work = object()

        def detach():
            """Admitted tool waits release the conversation while retaining maintenance protection."""
            nonlocal detached
            if detached or len(self._background) >= self.background_limit:
                return False
            detached = True
            self._dialogues.remove(scope)
            self._background.add(background_work)
            self._notify()
            return True

        try:
            yield detach
        finally:
            if detached:
                self._background.remove(background_work)
            else:
                self._dialogues.remove(scope)
            self._notify()

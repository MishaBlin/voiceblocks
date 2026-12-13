"""Local WebSocket bridge between Docker bot and the host's integrated server."""
from __future__ import annotations

import asyncio
import time
import uuid
from aiohttp import web, WSMsgType


class MinecraftBridge:
    def __init__(self):
        self.ws = None
        self.session_id = None
        self.enabled = False
        self.run_id = uuid.uuid4().hex
        self.runner = None
        self.lock = asyncio.Lock()
        self.seen = {}
        self.dropped = 0
        self.last_result = None
        self.app = web.Application(client_max_size=16384)
        self.app.router.add_get('/ws', self.connect)

    def session(self):
        return self.session_id if self.ws is not None and not self.ws.closed else None

    async def start(self, host='127.0.0.1', port=8765):
        # Docker explicitly binds its container interface; Compose publishes
        # that port on Windows loopback ONLY, never the LAN/public interface.
        self.runner = web.AppRunner(self.app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, host, port).start()

    def control(self):
        return {'type': 'control', 'version': 1, 'session': self.session_id,
                'run_id': self.run_id, 'active': self.enabled}

    async def connect(self, request):
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=16384)
        await ws.prepare(request)
        try:
            hello = await ws.receive_json(timeout=5)
            session = str(uuid.UUID(hello.get('session', '')))
            if hello.get('type') != 'hello' or hello.get('version') != 1:
                await ws.close(code=1008, message=b'Unsupported protocol')
                return ws
            async with self.lock:
                old = self.ws
                self.ws, self.session_id = ws, session
                self.run_id = uuid.uuid4().hex
                self.seen.clear()
                self.last_result = None
                if old is not None and not old.closed:
                    await old.close(code=1012, message=b'New game connection')
                await ws.send_json(self.control())
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    data = message.json()
                    if data.get('session') == session and data.get('type') == 'result':
                        # Numeric result only; never speech or arbitrary console output.
                        self.last_result = {'removed': max(0, int(data.get('removed', 0))),
                                            'event_id': str(data.get('event_id', ''))[:256]}
        except (ValueError, TypeError, KeyError, asyncio.TimeoutError, ConnectionError):
            await ws.close(code=1008)
        finally:
            if self.ws is ws:
                self.ws = None
                self.session_id = None
        return ws

    async def set_active(self, active):
        async with self.lock:
            if self.enabled != active:
                self.enabled = active
                self.run_id = uuid.uuid4().hex
                self.seen.clear()
            if self.session():
                try:
                    await self.ws.send_json(self.control())
                    return True
                except (ConnectionError, RuntimeError):
                    return False
            return False

    async def enqueue(self, event):
        async with self.lock:
            if not self.enabled or not self.session():
                return False
            now = time.monotonic()
            self.seen = {key: expiry for key, expiry in self.seen.items() if expiry > now}
            if event.event_id in self.seen:
                return False
            if len(self.seen) >= 2000:
                self.dropped += 1
                return False
            data = {'type': 'event', 'version': 1, 'session': self.session_id,
                    'run_id': self.run_id, 'event_id': event.event_id,
                    'group_id': event.group_id, 'expires_at': time.time() + 10}
            try:
                await self.ws.send_json(data)
                self.seen[event.event_id] = now + 60
                return True
            except (ConnectionError, RuntimeError):
                return False

    async def close(self):
        await self.set_active(False)
        if self.ws is not None:
            await self.ws.close()
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

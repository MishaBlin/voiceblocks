import asyncio
import time
import uuid
from types import SimpleNamespace

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from voiceblocks.bridge import MinecraftBridge


async def attach(client, url, session=None):
    ws = await client.ws_connect(url)
    session = session or str(uuid.uuid4())
    await ws.send_json({'type': 'hello', 'version': 1, 'session': session})
    control = await ws.receive_json(timeout=2)
    return ws, session, control


def test_websocket_event_control_and_result():
    async def check():
        b = MinecraftBridge()
        async with TestServer(b.app) as server, ClientSession() as client:
            ws, session, initial = await attach(client, server.make_url('/ws'))
            assert initial['active'] is False
            assert b.session() == session
            assert not await b.enqueue(SimpleNamespace(event_id='not-started'))
            await b.set_active(True)
            control = await ws.receive_json(timeout=2)
            assert control['active']
            event = SimpleNamespace(event_id='one', group_id='blocks_stone')
            assert await b.enqueue(event)
            received = await ws.receive_json(timeout=2)
            assert received['type'] == 'event'
            assert received['session'] == session
            assert received['run_id'] == control['run_id']
            assert received['group_id'] == 'blocks_stone'
            assert received['expires_at'] > time.time()
            assert 'text' not in received
            assert not await b.enqueue(event)
            await ws.send_json({'type': 'result', 'session': session, 'event_id': 'one', 'removed': 12345})
            for _ in range(20):
                if b.last_result:
                    break
                await asyncio.sleep(0.01)
            assert b.last_result['removed'] == 12345
            await b.set_active(False)
            stopped = await ws.receive_json(timeout=2)
            assert not stopped['active']
            assert stopped['run_id'] != control['run_id']
            assert not await b.enqueue(SimpleNamespace(event_id='two'))
            await ws.close()
        await b.close()
    asyncio.run(check())


def test_no_connection_does_not_send():
    async def check():
        b = MinecraftBridge()
        assert b.session() is None
        assert not await b.set_active(True)
        assert not await b.enqueue(SimpleNamespace(event_id='one'))
        await b.close()
    asyncio.run(check())


def test_reconnect_has_new_session_and_run_no_replay():
    async def check():
        b = MinecraftBridge()
        await b.set_active(True)
        async with TestServer(b.app) as server, ClientSession() as client:
            ws, old_session, old_control = await attach(client, server.make_url('/ws'))
            event = SimpleNamespace(event_id='old', group_id='stone')
            await b.enqueue(event)
            await ws.receive_json(timeout=2)
            await ws.close()
            ws2, new_session, new_control = await attach(client, server.make_url('/ws'))
            assert new_session != old_session
            assert new_control['run_id'] != old_control['run_id']
            assert new_control['active'] is True
            # No outbound retry queue exists; old events are not replayed.
            await b.set_active(False)
            message = await ws2.receive_json(timeout=2)
            assert message['type'] == 'control'
            await ws2.close()
        await b.close()
    asyncio.run(check())


def test_invalid_handshake_is_rejected():
    async def check():
        b = MinecraftBridge()
        async with TestServer(b.app) as server, ClientSession() as client:
            ws = await client.ws_connect(server.make_url('/ws'))
            await ws.send_json({'type': 'hello', 'version': 1, 'session': 'not-a-world'})
            await ws.receive(timeout=2)
            assert b.session() is None
            await ws.close()
        await b.close()
    asyncio.run(check())


def test_stop_start_new_run_and_same_word_can_fire_again():
    async def check():
        b = MinecraftBridge()
        async with TestServer(b.app) as server, ClientSession() as client:
            ws, _, _ = await attach(client, server.make_url('/ws'))
            await b.set_active(True)
            first = await ws.receive_json(timeout=2)
            await b.set_active(False)
            await ws.receive_json(timeout=2)
            await b.set_active(True)
            second = await ws.receive_json(timeout=2)
            assert first['run_id'] != second['run_id']
            assert await b.enqueue(SimpleNamespace(event_id='new-mention', group_id='stone'))
            data = await ws.receive_json(timeout=2)
            assert data['run_id'] == second['run_id']
            await ws.close()
        await b.close()
    asyncio.run(check())

"""Proxy authentication, destination isolation and byte-preserving CONNECT."""
import asyncio
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('factory_beijing_proxy', Path(__file__).resolve().parents[2] / 'scripts/beijing_proxy.py')
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


@pytest.mark.parametrize('value', ['example.test:80', 'example.test', 'user@example.test:443', 'example.test/path:443'])
def test_only_explicit_https_destinations_are_supported(value):
    with pytest.raises(ValueError):
        proxy.destination(value)


def test_private_network_destinations_are_rejected_after_dns_resolution():
    async def run():
        for host in ['127.0.0.1', '::1', '10.0.0.1', '169.254.169.254', '224.0.0.1']:
            with pytest.raises(ValueError, match='Private'):
                await proxy.public_addresses(host, 443)
    asyncio.run(run())


def test_proxy_requires_credentials_before_opening_any_tunnel():
    async def run():
        opened = []
        async def forbidden(*args, **kwargs):
            opened.append(args)
            raise AssertionError('Unauthorized tunnel')
        handler = proxy.Proxy('fixture-credential', dial=forbidden)
        async with await asyncio.start_server(handler.handle, '127.0.0.1', 0, limit=32768) as server:
            reader, writer = await asyncio.open_connection('127.0.0.1', server.sockets[0].getsockname()[1])
            writer.write(b'CONNECT example.test:443 HTTP/1.1\r\nHost: example.test\r\n\r\n')
            await writer.drain()
            assert b'407 Proxy Authentication Required' in await reader.read()
            writer.close()
            await writer.wait_closed()
        assert opened == []
    asyncio.run(run())


def test_connect_preserves_bytes_and_does_not_forward_proxy_credentials(monkeypatch):
    async def run():
        received = []
        async def echo(reader, writer):
            try:
                while data := await reader.read(1024):
                    received.append(data)
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        async with await asyncio.start_server(echo, '127.0.0.1', 0) as upstream:
            port = upstream.sockets[0].getsockname()[1]
            async def addresses(*args):
                return ['93.184.215.14']
            monkeypatch.setattr(proxy, 'public_addresses', addresses)
            async def dial(address, requested_port, **kwargs):
                assert address == '93.184.215.14' and requested_port == 443
                return await asyncio.open_connection('127.0.0.1', port)
            handler = proxy.Proxy('fixture-credential', dial=dial)
            async with await asyncio.start_server(handler.handle, '127.0.0.1', 0, limit=32768) as server:
                reader, writer = await asyncio.open_connection('127.0.0.1', server.sockets[0].getsockname()[1])
                writer.write(('CONNECT example.test:443 HTTP/1.1\r\nProxy-Authorization: ' + handler.authorization + '\r\n\r\n').encode())
                await writer.drain()
                assert b'200 Connection Established' in await reader.readuntil(b'\r\n\r\n')
                message = bytes(range(256))
                writer.write(message)
                await writer.drain()
                assert await reader.readexactly(len(message)) == message
                writer.close()
                await writer.wait_closed()
                await asyncio.sleep(.01)
            assert b''.join(received) == message
    asyncio.run(run())


@pytest.mark.parametrize('host', ['douyin.com', 'CREATOR.DOUYIN.COM.', 'auth.zijieapi.com'])
def test_creator_domains_include_exact_root_and_valid_subdomains(host):
    assert proxy.douyin_destination(host)


@pytest.mark.parametrize('host', ['notdouyin.com', 'douyin.com.example.org', '.douyin.com',
                                  'bad..douyin.com', '-bad.douyin.com', 'cp.kuaishou.com'])
def test_creator_domains_exclude_lookalikes_and_other_platforms(host):
    assert not proxy.douyin_destination(host)


def test_wifi_is_opt_in_and_scoped_to_the_douyin_process(tmp_path, monkeypatch):
    monkeypatch.setattr(proxy, 'ROOT', tmp_path)
    monkeypatch.setattr(proxy.sys, 'platform', 'darwin')
    monkeypatch.setenv('FACTORY_BEIJING_PROXY_TOKEN', 'x' * 32)
    key = 'FACTORY_DOUYIN_WIFI_INTERFACE'
    monkeypatch.delenv(key, raising=False)
    assert proxy.server_settings(proxy.PORT, 'douyin')[1] is None
    runtime = tmp_path / '.runtime'
    runtime.mkdir()
    (runtime / 'beijing-proxy.env').write_text(key + '=en9\n')
    assert proxy.server_settings(proxy.PORT, 'douyin')[1] == 'en9'
    monkeypatch.setenv(key, 'en8')
    assert proxy.server_settings(proxy.PORT, 'douyin')[1] == 'en8'
    for other in ('kuaishou', None):
        assert proxy.server_settings(proxy.PORT, other)[1] is None
    with pytest.raises(SystemExit):
        proxy.server_settings(proxy.KUAISHOU_PORT, 'douyin')
    monkeypatch.setenv(key, 'utun9')
    with pytest.raises(SystemExit):
        proxy.server_settings(proxy.PORT, 'douyin')


def test_wifi_uses_only_interface_dns_and_public_answers(monkeypatch):
    monkeypatch.setattr(proxy.sys, 'platform', 'darwin')
    monkeypatch.setattr(proxy, '_check_direct_policy', lambda: None)
    replies = iter(['alias.example.org.\n1.1.1.1\n1.1.1.1', '1.1.1.1\n127.0.0.1'])
    def output(command, *args, **kwargs):
        if command.endswith('/ipconfig'):
            return '192.0.2.1' if args[0] == 'getifaddr' else '192.0.2.2 192.0.2.3'
        if command.endswith('/route'):
            return 'interface: ' + ('en9' if args[-1] == '192.0.2.3' else 'utun9')
        assert command.endswith('/dig')
        assert '+tries=2' in args
        assert args[-5:] == ('-b', '192.0.2.1', '@192.0.2.3', 'creator.douyin.com.', 'A')
        return next(replies)
    monkeypatch.setattr(proxy, '_mac_output', output)
    assert proxy.wifi_addresses('creator.douyin.com', 'en9') == (['1.1.1.1'], '192.0.2.1')
    with pytest.raises(ValueError, match='Private'):
        proxy.wifi_addresses('creator.douyin.com', 'en9')


def test_denied_wifi_must_not_retry_through_default_route(monkeypatch):
    def denied():
        raise OSError('policy denied')
    monkeypatch.setattr(proxy.sys, 'platform', 'darwin')
    monkeypatch.setattr(proxy, '_check_direct_policy', denied)
    monkeypatch.setattr(proxy, 'public_addresses', lambda *_: pytest.fail('unexpected fallback'))
    handler = proxy.Proxy('fixture', douyin_wifi='en9')
    with pytest.raises(OSError, match='policy denied'):
        asyncio.run(handler.connect('creator.douyin.com', 443))


def test_only_matching_connections_use_the_wifi_socket(monkeypatch):
    from unittest.mock import AsyncMock
    default = AsyncMock(return_value='default')
    bound = AsyncMock(side_effect=[OSError(), 'bound'])
    monkeypatch.setattr(proxy, 'public_addresses', AsyncMock(return_value=['1.1.1.1']))
    monkeypatch.setattr(proxy, 'wifi_addresses', lambda *_: (['1.1.1.1', '1.0.0.1'], '192.0.2.1'))
    monkeypatch.setattr(proxy, 'wifi_connection', bound)
    handler = proxy.Proxy('fixture', douyin_wifi='en9', dial=default)
    assert asyncio.run(handler.connect('creator.douyin.com', 443)) == 'bound'
    bound.assert_awaited_with('1.0.0.1', 443, 'en9', '192.0.2.1')
    default.assert_not_awaited()
    assert asyncio.run(handler.connect('example.org', 443)) == 'default'
    default.assert_awaited_once()


def test_douyin_wifi_can_load_works_while_cdn_tunnels_are_open():
    async def run():
        ordinary = proxy.Proxy('fixture')
        creator = proxy.Proxy('fixture', douyin_wifi='en9')
        for _ in range(64):
            await asyncio.wait_for(ordinary.capacity.acquire(), timeout=1)
            await asyncio.wait_for(creator.capacity.acquire(), timeout=1)
        assert ordinary.capacity.locked()
        assert not creator.capacity.locked()
    asyncio.run(run())

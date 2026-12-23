#!/usr/bin/env python3
"""Private CONNECT proxy using this host's real network, without upstream proxies.

Only loopback clients with the generated credential can open HTTPS tunnels.
TLS remains end-to-end; request contents and credentials are never logged.
"""
import argparse
import asyncio
import base64
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
UNIT = "short-video-ai-factory-beijing-proxy.service"
PORT = 18791
KUAISHOU_UNIT = "short-video-ai-factory-kuaishou-proxy.service"
KUAISHOU_PORT = 18792

# Only used by the isolated Douyin creator browser. Other requests keep the
# system's routing policy, including the VPN and other creator platforms.
DOUYIN_DOMAINS = (
    'douyin.com', 'douyincdn.com', 'douyinvod.com', 'douyinpic.com', 'douyinstatic.com',
    'bytedance.com', 'bytednsdoc.com', 'byteimg.com', 'bytegoofy.com', 'snssdk.com',
    'zijieapi.com', 'yhgfb-cn-static.com', 'pstatp.com', 'toutiao.com', 'ibytedtos.com',
)


def douyin_destination(host):
    name = host.lower().removesuffix('.')
    if len(name) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                              for label in name.split('.')):
        return False
    return any(name == root or name.endswith('.' + root) for root in DOUYIN_DOMAINS)


def _mac_output(*args, timeout=2):
    try:
        return subprocess.check_output(
            args, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C', 'HOME': '/var/empty'},
            cwd='/', timeout=timeout,
        ).strip()
    except subprocess.SubprocessError as exc:
        raise OSError('Wi-Fi network check failed') from exc


def _check_direct_policy():
    name = f'local.chinadirect.wifi-{os.getuid()}'
    helper = Path('/Library/PrivilegedHelperTools') / name
    try:
        details = helper.lstat()
    except FileNotFoundError:
        if os.path.lexists(f'/Library/LaunchDaemons/{name}.plist'):
            raise OSError('Wi-Fi routing helper unavailable')
        return
    if not stat.S_ISREG(details.st_mode) or details.st_uid or details.st_mode & 0o6022:
        raise OSError('Untrusted Wi-Fi routing helper')
    _mac_output(str(helper), '--allows-direct', timeout=1)


def wifi_addresses(host, interface):
    """Recheck the live DHCP configuration. Never inherit the service's secrets."""
    if sys.platform != 'darwin' or not re.fullmatch(r'en[0-9]+', interface) or not douyin_destination(host):
        raise ValueError('Invalid Douyin Wi-Fi destination or interface')
    _check_direct_policy()
    source = ipaddress.IPv4Address(_mac_output('/usr/sbin/ipconfig', 'getifaddr', interface))
    if source.is_unspecified or source.is_loopback or source.is_multicast or source.is_link_local:
        raise OSError('Wi-Fi has no usable address')
    servers = _mac_output('/usr/sbin/ipconfig', 'getoption', interface, 'domain_name_server')
    for value in servers.split()[:3]:
        try:
            server = ipaddress.IPv4Address(value)
            if server.is_loopback or server.is_unspecified or server.is_multicast or server.is_reserved:
                continue
            route = _mac_output('/sbin/route', '-n', 'get', str(server))
            if not any(line.split() == ['interface:', interface] for line in route.splitlines()):
                continue
            # A burst of browser requests can lose the first UDP response.
            # Retry on this Wi-Fi resolver without consulting the default DNS.
            answer = _mac_output('/usr/bin/dig', '+short', '+tries=2', '+time=2',
                                 '-b', str(source), '@' + str(server), host.lower().rstrip('.') + '.', 'A',
                                 timeout=5)
        except (OSError, ipaddress.AddressValueError):
            continue
        addresses = []
        for line in answer.splitlines():
            try:
                address = ipaddress.IPv4Address(line.strip())
            except ipaddress.AddressValueError:
                continue  # CNAME
            if not address.is_global or address.is_multicast:
                raise ValueError('Private destinations are not supported')
            addresses.append(str(address))
        if addresses:
            return list(dict.fromkeys(addresses)), str(source)
    raise OSError('No Wi-Fi DNS response for the creator portal')


async def wifi_connection(address, port, interface, source):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        # Darwin netinet/in.h. Some Python builds omit IP_BOUND_IF.
        sock.setsockopt(socket.IPPROTO_IP, getattr(socket, 'IP_BOUND_IF', 25), socket.if_nametoindex(interface))
        sock.bind((source, 0))
        await asyncio.get_running_loop().sock_connect(sock, (address, port))
        return await asyncio.open_connection(sock=sock, limit=65536)
    except BaseException:
        sock.close()
        raise


async def public_addresses(host, port):
    records = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM), timeout=15)
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    if not addresses or any(not ipaddress.ip_address(address).is_global or ipaddress.ip_address(address).is_multicast for address in addresses):
        raise ValueError("Private destinations are not supported")
    return sorted(addresses, key=lambda address: ":" in address)


def destination(authority):
    host, sep, port = authority.rpartition(":")
    if not sep or not host or port != "443" or any(c in host for c in "/@?#\\"):
        raise ValueError("Only explicit HTTPS destinations on port 443 are supported")
    host = host.removeprefix("[").removesuffix("]")
    return host, 443


async def relay(reader, writer):
    while data := await asyncio.wait_for(reader.read(65536), timeout=300):
        writer.write(data)
        await writer.drain()


class Proxy:
    def __init__(self, token, *, dial=asyncio.open_connection, douyin_wifi=None):
        self.authorization = "Basic " + base64.b64encode(("factory:" + token).encode()).decode()
        # The desktop creator portal uses many concurrent HTTP/1.1 CDN
        # connections. Idle keep-alives must leave room for the works API.
        self.capacity = asyncio.Semaphore(256 if douyin_wifi else 64)
        self.dial = dial
        self.douyin_wifi = douyin_wifi

    async def connect(self, host, port):
        wifi = self.douyin_wifi
        if wifi and douyin_destination(host):
            addresses, source = await asyncio.wait_for(
                asyncio.to_thread(wifi_addresses, host, wifi), timeout=15)
        else:
            wifi = None
            addresses = await public_addresses(host, port)
        for address in addresses[:4]:
            try:
                operation = (wifi_connection(address, port, wifi, source) if wifi
                             else self.dial(address, port, limit=65536))
                return await asyncio.wait_for(operation, timeout=15)
            except OSError:
                continue
        raise OSError('Destination unavailable')

    async def handle(self, reader, writer):
        upstream = None
        connected = False
        tasks = []
        try:
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
            lines = header.decode("iso-8859-1").split("\r\n")
            method, target, version = lines[0].split(" ")
            if version not in {"HTTP/1.0", "HTTP/1.1"}:
                raise ValueError("Invalid HTTP version")
            if method == "GET" and target == "/health":
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 15\r\nConnection: close\r\n\r\n{"status":"ok"}')
                await writer.drain()
                return
            headers = {}
            for line in lines[1:]:
                if not line:
                    continue
                key, value = line.split(":", 1)
                if key.lower() in headers:
                    raise ValueError("Duplicate header")
                headers[key.lower()] = value.strip()
            if not hmac.compare_digest(headers.get("proxy-authorization", "").encode("iso-8859-1"), self.authorization.encode("ascii")):
                writer.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="factory"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                await writer.drain()
                return
            if method != "CONNECT":
                raise ValueError("Only CONNECT is supported")
            host, port = destination(target)
            async with self.capacity:
                remote_reader, upstream = await self.connect(host, port)
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                connected = True
                tasks = [asyncio.create_task(relay(reader, upstream)),
                         asyncio.create_task(relay(remote_reader, writer))]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            if not connected and not writer.is_closing():
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            for stream in (upstream, writer):
                if stream:
                    stream.close()
                    try:
                        await asyncio.wait_for(stream.wait_closed(), timeout=3)
                    except (OSError, asyncio.TimeoutError):
                        pass


def server_settings(port, platform):
    values = {}
    if sys.platform == 'darwin' and platform == 'douyin':
        from dotenv import dotenv_values
        path = ROOT / '.runtime/beijing-proxy.env'
        if path.is_file():
            values = dotenv_values(path, interpolate=False)
    token = os.environ.get("FACTORY_BEIJING_PROXY_TOKEN", values.get("FACTORY_BEIJING_PROXY_TOKEN")) or ""
    if len(token) < 24:
        raise SystemExit("Private proxy credential is missing")
    key = 'FACTORY_DOUYIN_WIFI_INTERFACE'
    wifi = os.environ.get(key, values.get(key)) if platform == 'douyin' else None
    if wifi and (sys.platform != 'darwin' or not re.fullmatch(r'en[0-9]+', wifi) or port == KUAISHOU_PORT):
        raise SystemExit('Douyin Wi-Fi binding requires a dedicated macOS interface and port')
    return token, wifi


async def serve(port, platform=None):
    token, wifi = server_settings(port, platform)
    server = await asyncio.start_server(Proxy(token, douyin_wifi=wifi).handle,
                                        "127.0.0.1", port, limit=32768, backlog=64)
    async with server:
        await server.serve_forever()


def install(platform=None):
    runtime = ROOT / ".runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    dedicated = platform == 'kuaishou'
    unit_name, port = (KUAISHOU_UNIT, KUAISHOU_PORT) if dedicated else (UNIT, PORT)
    env = runtime / ("kuaishou-proxy.env" if dedicated else "beijing-proxy.env")
    if not env.exists():
        env.touch(mode=0o600, exist_ok=False)
        env.write_text("FACTORY_BEIJING_PROXY_TOKEN=" + secrets.token_urlsafe(32) + "\n")
    env.chmod(0o600)
    if dedicated:
        client = runtime / 'kuaishou-publishing.env'
        if not client.exists():
            token = env.read_text().strip().split('=', 1)[1]
            client.touch(mode=0o600, exist_ok=False)
            client.write_text(f'CREATOR_BROWSER_PROXY_KUAISHOU=http://factory:{token}@127.0.0.1:{port}\n')
        client.chmod(0o600)
    directory = Path.home() / ".config/systemd/user"
    directory.mkdir(parents=True, exist_ok=True)
    python = ROOT / ".venv/bin/python"
    unit = directory / unit_name
    unit.write_text(f'''[Unit]
Description=Content Factory private {'Kuaishou' if dedicated else 'Beijing'} egress proxy
After=network-online.target

[Service]
Type=simple
EnvironmentFile={env}
WorkingDirectory={ROOT}
ExecStart={json.dumps(str(python))} {json.dumps(str(Path(__file__).resolve()))} --port {port}
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only

[Install]
WantedBy=default.target
''')
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", unit_name], check=True, capture_output=True)
    print("Private loopback proxy installed; credentials remain in runtime storage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--platform", choices=['douyin', 'kuaishou'])
    parser.add_argument("--port", type=int, default=PORT)
    arguments = parser.parse_args()
    if arguments.install and arguments.platform == 'douyin':
        parser.error('The macOS Douyin proxy runs in the foreground without --install')
    if arguments.install:
        install(arguments.platform)
    else:
        asyncio.run(serve(arguments.port, arguments.platform))

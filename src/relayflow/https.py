"""Send one HTTPS POST to a checked IP. No proxies or redirects."""

import asyncio
import ssl
import time
from asyncio import open_connection

import h11

from relayflow.core.destinations import check_destination
from relayflow.core.endpoints import EndpointConfig
from relayflow.core.signatures import signature


class WebhookSender:
    def __init__(self) -> None:
        self.context = ssl.create_default_context()

    async def post(
        self, config: EndpointConfig, body: bytes, delivery_id: str, signing_key: bytes
    ) -> int:
        url = config.url
        ip = await check_destination(url)
        host = url.host
        assert host is not None
        reader, writer = await open_connection(
            ip,
            443,
            ssl=self.context,
            server_hostname=host,
            ssl_shutdown_timeout=1,
            limit=16384,
        )
        try:
            conn = h11.Connection(h11.CLIENT)
            timestamp = str(int(time.time()))
            request = h11.Request(
                method="POST",
                target=url.path or "/",
                headers=[
                    ("Host", host),
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body))),
                    ("Connection", "close"),
                    ("X-RelayFlow-Delivery", delivery_id),
                    ("X-RelayFlow-Timestamp", timestamp),
                    ("X-RelayFlow-Signature", signature(timestamp, body, signing_key)),
                ],
            )
            for frame in (request, h11.Data(data=body), h11.EndOfMessage()):
                data = conn.send(frame)
                if data:
                    writer.write(data)
            await writer.drain()
            return await _read_status(conn, reader)
        finally:
            writer.close()


async def _read_status(conn: h11.Connection, reader: asyncio.StreamReader) -> int:
    # Cap aggregate header bytes, including informational responses.
    remaining = 16384
    while True:
        event = conn.next_event()
        if isinstance(event, h11.Response):
            return event.status_code
        if isinstance(event, h11.InformationalResponse) and event.status_code != 101:
            continue
        if event is not h11.NEED_DATA or remaining <= 0:
            raise h11.RemoteProtocolError("Invalid HTTP response")
        chunk = await reader.read(min(remaining, 4096))
        if not chunk:
            raise h11.RemoteProtocolError("Missing final status")
        remaining -= len(chunk)
        conn.receive_data(chunk)

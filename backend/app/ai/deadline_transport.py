"""Bound a complete HTTP response, including routers' whitespace keepalives."""

from __future__ import annotations

import json
from app.ai.coordinator import ai_slot
import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx


class DeadlineTransport(httpx.BaseTransport):
    """Keep the synchronous SDK contract while cancelling async I/O on expiry.

    HTTPX's ordinary timeout is per socket operation. A router can keep that
    timeout alive indefinitely by sending whitespace. This transport reads the
    entire response within one deadline and closes its connection on timeout.
    """

    def __init__(self, timeout: float) -> None:
        self.timeout = float(timeout)

    async def _send(self, request: httpx.Request) -> httpx.Response:
        async def exchange() -> httpx.Response:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                outgoing = client.build_request(request.method, request.url,
                    headers=request.headers, content=request.read())
                response = await client.send(outgoing, stream=True)
                try:
                    # Preserve raw bytes: the synchronous client decodes once.
                    headers = response.headers.copy()
                    if response.is_stream_consumed:
                        body = response.content
                        headers.pop("content-encoding", None)
                        headers.pop("content-length", None)
                    else:
                        body = b"".join([chunk async for chunk in response.aiter_raw()])
                    return httpx.Response(response.status_code, headers=headers,
                                          stream=httpx.ByteStream(body), request=request)
                finally:
                    await response.aclose()

        try:
            return await asyncio.wait_for(exchange(), timeout=self.timeout)
        except asyncio.TimeoutError as error:
            raise httpx.ReadTimeout("AI response exceeded its total deadline", request=request) from error

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            payload = json.loads(request.read())
        except (ValueError, TypeError):
            return self._handle_admitted(request)
        if not isinstance(payload, dict) or not payload.get('model'):
            return self._handle_admitted(request)
        base = str(request.url).removesuffix('/chat/completions')
        with ai_slot(base, payload.get('model', ''), lease_seconds=self.timeout+30):
            return self._handle_admitted(request)

    def _handle_admitted(self, request: httpx.Request) -> httpx.Response:
        if self.timeout <= 0:
            raise httpx.ReadTimeout("AI request deadline exhausted", request=request)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._send(request))
        # A sync AI call may also arrive from an async application endpoint.
        # Its private loop owns cancellation; no inference is left running.
        with ThreadPoolExecutor(max_workers=1) as worker:
            return worker.submit(lambda: asyncio.run(self._send(request))).result()


def deadline_client(timeout: float) -> httpx.Client:
    return httpx.Client(transport=DeadlineTransport(timeout), timeout=timeout,
                        follow_redirects=False)

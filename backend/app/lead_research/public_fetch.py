"""Bounded public-page reads with DNS pinning and checked redirects."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit


def public_destination(url: str) -> tuple[str, int, str]:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Research URL must be a public HTTP(S) URL")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port not in {80, 443}:
        raise ValueError("Research URL must use port 80 or 443")
    host = parsed.hostname.rstrip(".")
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    public = {ipaddress.ip_address(item[4][0]) for item in addresses}
    if not public or any(not address.is_global for address in public):
        raise ValueError("Research URL resolves to a private or reserved address")
    selected = min(public, key=lambda address: (address.version != 4, int(address)))
    return host, port, str(selected)


def fetch_public_page(url: str, *, timeout: float = 15, max_bytes: int = 1_000_000,
                      max_redirects: int = 3) -> SimpleNamespace:
    """Read a public page without proxies or a second, unchecked DNS resolution."""
    deadline = time.monotonic() + timeout
    current = url
    try:
        for _ in range(max_redirects + 1):
            host, port, address = public_destination(current)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Page read deadline exhausted")
            parsed = urlsplit(current)
            connection = http.client.HTTPConnection(host, port, timeout=remaining)
            sock = socket.create_connection((address, port), timeout=remaining)
            try:
                if parsed.scheme == "https":
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
                connection.sock = sock
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
                connection.request("GET", path, headers={
                    "User-Agent": "LeadHunterPro/1.0 (research bot)", "Accept-Encoding": "identity",
                })
                response = connection.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader("Location")
                    if not location:
                        raise ValueError("Redirect has no destination")
                    current = urljoin(current, location)
                    continue
                if not 200 <= response.status < 300:
                    raise ValueError("Page returned a non-success status")
                content_type = response.getheader("Content-Type", "").lower()
                if content_type and not any(value in content_type for value in ["text/", "application/xhtml"]):
                    raise ValueError("Research page is not readable text")
                chunks, size = [], 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Page read deadline exhausted")
                    sock.settimeout(remaining)
                    chunk = response.read(min(65536, max_bytes + 1 - size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError("Research page exceeds the size limit")
                raw = b"".join(chunks)
                charset = response.headers.get_content_charset() or "utf-8"
                return SimpleNamespace(ok=True, html=raw.decode(charset, errors="replace"), url=current, error="")
            finally:
                connection.close()
                sock.close()
        raise ValueError("Research page exceeded the redirect limit")
    except (OSError, ValueError, TimeoutError, http.client.HTTPException) as error:
        return SimpleNamespace(ok=False, html="", url=current, error=str(error))

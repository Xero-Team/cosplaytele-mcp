from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlencode, urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

RETRY_ATTEMPTS = 3
RETRY_BACKOFF = 0.4
RETRY_STATUSES = frozenset({429, 502, 503, 504})
HTTP_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)
HTTP_TIMEOUT = httpx.Timeout(30.0, connect=15.0)
CACHE_TTL = 60.0
CACHE_SIZE = 128
MAX_REDIRECTS = 5
USE_CLIENT_TIMEOUT: Final = object()


class OutboundUrlError(httpx.RequestError):
    """A request attempted to leave the configured source-site allowlist."""


class AssetTooLargeError(Exception):
    """A streamed binary asset exceeded the caller's byte budget."""

    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"asset is {size} bytes; limit is {limit} bytes")
        self.size = size
        self.limit = limit


def describe_error(exc: BaseException) -> str:
    parts: list[str] = [type(exc).__name__]
    text = str(exc).strip()
    if text:
        parts.append(text)
    cause = exc.__cause__ or exc.__context__
    if cause is not None and cause is not exc:
        nested = type(cause).__name__
        nested_text = str(cause).strip()
        parts.append(f"{nested}: {nested_text}" if nested_text else nested)
    return ": ".join(parts)


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass
class _CacheEntry:
    expires: float
    status_code: int
    headers: list[tuple[str, str]]
    content: bytes
    url: str


class Http:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        cache_ttl: float = CACHE_TTL,
        cache_size: int = CACHE_SIZE,
        allowed_hosts: tuple[str, ...] = (),
    ) -> None:
        self.client = client
        self._cache_ttl = cache_ttl
        self._cache_size = cache_size
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._allowed_hosts = tuple(
            ((urlparse(host).hostname or host).lower().removeprefix("www."))
            for host in allowed_hosts
        )

    async def get(
        self,
        url: str,
        *,
        referer: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | httpx.Timeout | object | None = USE_CLIENT_TIMEOUT,
        cache: bool = True,
        retry: bool = True,
    ) -> httpx.Response:
        self._validate_url(url)
        request_headers = dict(headers or {})
        if referer:
            request_headers.setdefault("Referer", referer)
        key = _cache_key(url, params, request_headers)
        cached = self._cache_take(key) if cache else None
        if cached is not None:
            return cached
        last_error: BaseException | None = None
        attempts = RETRY_ATTEMPTS if retry else 1
        for attempt in range(attempts):
            try:
                response = await self._get_following_safe_redirects(
                    url, params=params, headers=request_headers, timeout=timeout
                )
            except httpx.DecodingError as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise
                # A few upstream CDNs occasionally send a bad Content-Encoding header.
                # Retry without compression so the body can still be parsed safely.
                request_headers = {**request_headers, "Accept-Encoding": "identity"}
                logger.debug("retrying %s after response decoding failure", url)
                await asyncio.sleep(RETRY_BACKOFF * (attempt + 1))
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise
                logger.debug("retrying %s after %s", url, type(exc).__name__)
                await asyncio.sleep(RETRY_BACKOFF * (attempt + 1))
            else:
                if await self._handle_response(
                    response,
                    url=url,
                    key=key,
                    cache=cache,
                    attempt=attempt,
                    attempts=attempts,
                ):
                    return response
        raise last_error or RuntimeError(f"GET failed: {url}")

    async def _handle_response(
        self,
        response: httpx.Response,
        *,
        url: str,
        key: str,
        cache: bool,
        attempt: int,
        attempts: int,
    ) -> bool:
        """Return True when the response is final, or False after scheduling a retry."""
        if response.status_code in RETRY_STATUSES and attempt < attempts - 1:
            logger.debug("retryable HTTP %s for %s", response.status_code, url)
            await asyncio.sleep(RETRY_BACKOFF * (attempt + 1))
            return False
        response.raise_for_status()
        if cache:
            self._cache_put(key, response)
        return True

    async def _get_following_safe_redirects(
        self,
        url: str,
        *,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        timeout: float | httpx.Timeout | object | None,
    ) -> httpx.Response:
        current_url = url
        for redirect_count in range(MAX_REDIRECTS + 1):
            self._validate_url(current_url)
            request_args: dict[str, Any] = {"headers": headers, "follow_redirects": False}
            if redirect_count == 0:
                request_args["params"] = params
            # Omitting timeout is meaningfully different from timeout=None:
            # the former inherits AsyncClient's configured timeout.
            if timeout is not USE_CLIENT_TIMEOUT:
                request_args["timeout"] = timeout
            response = await self.client.get(current_url, **request_args)
            if not response.is_redirect:
                return response
            location = response.headers.get("location")
            if not location:
                return response
            if redirect_count == MAX_REDIRECTS:
                raise httpx.TooManyRedirects("Exceeded redirect limit", request=response.request)
            current_url = urljoin(str(response.url), location)
        raise AssertionError("unreachable")

    def _validate_url(self, url: str) -> None:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise OutboundUrlError(f"Invalid port in URL {url!r}", request=None) from exc
        if parsed.scheme not in {"http", "https"} or not host:
            raise OutboundUrlError("Only absolute http(s) URLs are allowed", request=None)
        if port not in {None, 80, 443}:
            raise OutboundUrlError(f"Port {port} is not allowed for {host}", request=None)
        if self._allowed_hosts and not any(
            host == allowed or host.endswith(f".{allowed}") for allowed in self._allowed_hosts
        ):
            raise OutboundUrlError(f"Host {host!r} is not an allowed source site", request=None)

    async def get_binary(
        self,
        url: str,
        *,
        max_bytes: int,
        referer: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[bytes, str]:
        """Stream a binary asset, enforcing a hard byte cap before buffering it.

        Returns (content, content_type). Unlike get(), the body is never cached
        and never read past max_bytes; the connection is closed as soon as the
        cap is exceeded. Raises AssetTooLargeError rather than returning oversized data.
        """
        request_headers = dict(headers or {})
        if referer:
            request_headers.setdefault("Referer", referer)
        last_error: BaseException | None = None
        for attempt in range(RETRY_ATTEMPTS):
            try:
                return await self._stream_binary(url, params, request_headers, max_bytes)
            except AssetTooLargeError:
                raise
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in RETRY_STATUSES or attempt >= RETRY_ATTEMPTS - 1:
                    raise
                last_error = exc
                await asyncio.sleep(RETRY_BACKOFF * (attempt + 1))
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_error = exc
                if attempt >= RETRY_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(RETRY_BACKOFF * (attempt + 1))
        raise last_error or RuntimeError(f"GET failed: {url}")

    async def _stream_binary(
        self,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        max_bytes: int,
    ) -> tuple[bytes, str]:
        current_url = url
        for redirect_count in range(MAX_REDIRECTS + 1):
            self._validate_url(current_url)
            request = self.client.build_request(
                "GET",
                current_url,
                params=params if redirect_count == 0 else None,
                headers=headers,
            )
            response = await self.client.send(request, stream=True, follow_redirects=False)
            if response.is_redirect:
                location = response.headers.get("location")
                next_url = urljoin(str(response.url), location) if location else None
                await response.aclose()
                if next_url is None:
                    return b"", response.headers.get("content-type", "")
                if redirect_count == MAX_REDIRECTS:
                    raise httpx.TooManyRedirects("Exceeded redirect limit", request=request)
                current_url = next_url
                continue
            try:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise AssetTooLargeError(int(declared), max_bytes)
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise AssetTooLargeError(total, max_bytes)
                    chunks.append(chunk)
                return b"".join(chunks), content_type
            finally:
                await response.aclose()
        raise AssertionError("unreachable")

    async def open_stream(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Open a streaming response, validating the target and every redirect hop.

        The caller owns the returned response and must await ``aclose()`` on it.
        Non-2xx responses are closed and re-raised as ``HTTPStatusError``.
        """
        request_headers = dict(headers or {})
        current_url = url
        for redirect_count in range(MAX_REDIRECTS + 1):
            self._validate_url(current_url)
            request = self.client.build_request(method, current_url, headers=request_headers)
            response = await self.client.send(request, stream=True, follow_redirects=False)
            if not response.is_redirect:
                try:
                    response.raise_for_status()
                except BaseException:
                    await response.aclose()
                    raise
                return response
            location = response.headers.get("location")
            await response.aclose()
            if not location:
                raise httpx.TooManyRedirects("Redirect without a location", request=request)
            if redirect_count == MAX_REDIRECTS:
                raise httpx.TooManyRedirects("Exceeded redirect limit", request=request)
            current_url = urljoin(str(response.url), location)
        raise AssertionError("unreachable")

    async def download_to(
        self,
        url: str,
        target: Path,
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int,
    ) -> int:
        """Stream a binary asset straight to ``target`` and return its byte size."""
        response = await self.open_stream(url, headers=headers)
        total = 0
        try:
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise AssetTooLargeError(int(declared), max_bytes)
            stream = await asyncio.to_thread(target.open, "wb")
            try:
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise AssetTooLargeError(total, max_bytes)
                    await asyncio.to_thread(stream.write, chunk)
            finally:
                await asyncio.to_thread(stream.close)
        finally:
            await response.aclose()
        return total

    async def get_html(
        self,
        url: str,
        *,
        referer: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cache: bool = True,
    ) -> HTMLParser:
        response = await self.get(url, referer=referer, params=params, headers=headers, cache=cache)
        return HTMLParser(response.text)

    async def get_json(
        self,
        url: str,
        *,
        referer: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | httpx.Timeout | object | None = USE_CLIENT_TIMEOUT,
        cache: bool = True,
    ) -> Any:
        response = await self.get(
            url,
            referer=referer,
            params=params,
            headers=headers,
            timeout=timeout,
            cache=cache,
        )
        return response.json()

    def _cache_take(self, key: str) -> httpx.Response | None:
        if self._cache_ttl <= 0:
            return None
        entry = self._cache.get(key)
        if entry is None:
            return None
        if entry.expires <= time.monotonic():
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return _response_from_cache(entry)

    def _cache_put(self, key: str, response: httpx.Response) -> None:
        if self._cache_ttl <= 0 or self._cache_size <= 0:
            return
        # HTTPX has already decoded the body; retaining these wire-level headers
        # would describe a different representation when the cached response is reused.
        headers = [
            (name, value)
            for name, value in response.headers.items()
            if name.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        self._cache[key] = _CacheEntry(
            expires=time.monotonic() + self._cache_ttl,
            status_code=response.status_code,
            headers=headers,
            content=response.content,
            url=str(response.url),
        )
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)


def _cache_key(
    url: str,
    params: dict[str, Any] | None,
    headers: dict[str, str] | None = None,
) -> str:
    key = url
    if params:
        items = sorted((str(name), str(value)) for name, value in params.items())
        key = f"{url}?{urlencode(items)}"
    if headers:
        extra = sorted(
            (name.lower(), value) for name, value in headers.items() if name.lower() != "referer"
        )
        if extra:
            key = f"{key}#{urlencode(extra)}"
    return key


def _response_from_cache(entry: _CacheEntry) -> httpx.Response:
    return httpx.Response(
        entry.status_code,
        headers=entry.headers,
        content=entry.content,
        request=httpx.Request("GET", entry.url),
    )

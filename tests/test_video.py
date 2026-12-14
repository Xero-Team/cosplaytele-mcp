import asyncio
import base64
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from cosplaytele_mcp import video
from cosplaytele_mcp.http import AssetTooLargeError, Http, OutboundUrlError
from cosplaytele_mcp.models import Gallery, VideoAsset
from cosplaytele_mcp.service import save_gallery_video
from cosplaytele_mcp.sources.base import SourceError


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _encrypt(plaintext: str, key: str) -> str:
    raw_key = key.encode()
    iv = bytes(range(16))
    pad = 16 - (len(plaintext) % 16)
    padded = (plaintext + chr(pad) * pad).encode()
    encryptor = Cipher(algorithms.AES(raw_key), modes.CBC(iv)).encryptor()
    blob = iv + encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(blob).decode()


def test_decrypt_video_url_roundtrip() -> None:
    key = "0f89f1e917284cd2a90fa1a13e196729"
    url = "https://cossora.stream/api-embed/abc/index.m3u8?token=x"
    assert video.decrypt_video_url(_encrypt(url, key), key) == url


def test_decrypt_video_url_rejects_off_host() -> None:
    key = "0f89f1e917284cd2a90fa1a13e196729"
    with pytest.raises(video.VideoError, match="not on the video host"):
        video.decrypt_video_url(_encrypt("https://evil.example/x.m3u8", key), key)


def test_decrypt_video_url_rejects_bad_key() -> None:
    # A non-16/24/32-byte key must be rejected before Cipher() is constructed.
    blob = base64.b64encode(bytes(range(16)) + b"x" * 16).decode()
    with pytest.raises(video.VideoError, match="key length"):
        video.decrypt_video_url(blob, "short-key")


def test_cossora_embed_urls_are_unique_and_validated() -> None:
    html = (
        '<iframe src="https://cossora.stream/embed/423af01b-3fa5-4ae9-8154-34ebd6cda6c1">'
        '<iframe src="https://cossora.stream/embed/423af01b-3fa5-4ae9-8154-34ebd6cda6c1">'
        '<iframe src="https://evil.example/embed/x">'
    )
    assert video.cossora_embed_urls(html) == [
        "https://cossora.stream/embed/423af01b-3fa5-4ae9-8154-34ebd6cda6c1"
    ]


def test_parse_master_playlist_picks_bandwidth_and_ignores_off_host() -> None:
    text = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=1080x1900\n"
        "https://cossora.stream/api-embed/a/master_1080.m3u8?token=x\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=8021122,RESOLUTION=1900p\n"
        "https://cossora.stream/api-embed/a/master_1900.m3u8?token=x\n"
        "https://evil.example/steal.m3u8\n"
    )
    playlist = video.parse_playlist(text, "https://cossora.stream/api-embed/a/index.m3u8")
    assert playlist.is_master is True
    assert max(playlist.entries)[1].endswith("master_1900.m3u8?token=x")
    assert all(video.video_allowed(url) for _, url in playlist.entries)


def test_parse_media_playlist_resolves_relative_segments() -> None:
    text = (
        "#EXTM3U\n"
        "#EXTINF:15.0,\n"
        "seg_000.ts\n"
        "#EXTINF:15.0,\n"
        "https://hls-cdn.cossora.stream/a/seg_001.ts\n"
    )
    playlist = video.parse_playlist(text, "https://cossora.stream/api-embed/a/media.m3u8")
    assert playlist.is_master is False
    assert [url for _, url in playlist.entries] == [
        "https://cossora.stream/api-embed/a/seg_000.ts",
        "https://hls-cdn.cossora.stream/a/seg_001.ts",
    ]


def test_video_allowed_restricts_hosts() -> None:
    assert video.video_allowed("https://cossora.stream/x")
    assert video.video_allowed("https://hls-cdn.cossora.stream/seg.ts")
    assert not video.video_allowed("https://evil.example/x")
    assert not video.video_allowed("https://cossora.stream.evil.example/x")


@pytest.mark.anyio
async def test_get_binary_enforces_cap_before_buffering() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"x" * 100)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client)
        with pytest.raises(AssetTooLargeError) as exc:
            await http.get_binary("https://example.com/img.jpg", max_bytes=10)
        assert exc.value.size >= 100
        assert exc.value.limit == 10


@pytest.mark.anyio
async def test_get_binary_rejects_off_allowlist_redirect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://example.com",))
        with pytest.raises(OutboundUrlError):
            await http.get_binary("https://example.com/img.jpg", max_bytes=1000)


@pytest.mark.anyio
async def test_get_binary_returns_content_and_type() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp2t"}, content=b"G@")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        content, content_type = await Http(client).get_binary(
            "https://example.com/seg.ts", max_bytes=1000
        )
    assert content == b"G@"
    assert content_type == "video/mp2t"


def test_stream_kind_trusts_a_declared_kind_and_falls_back_to_the_suffix() -> None:
    assert video.stream_kind("https://x.example/a.mp4", "embed") == "mp4"
    assert video.stream_kind("https://x.example/a/index.m3u8?token=1", "embed") == "hls"
    assert video.stream_kind("https://cossora.stream/embed/abc", "embed") == "embed"
    assert video.stream_kind("https://x.example/a.mp4", "hls") == "hls"


@pytest.mark.anyio
async def test_open_stream_forwards_range_and_rejects_off_allowlist_hosts() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("range", ""))
        return httpx.Response(
            206,
            headers={"content-range": "bytes 0-1/10", "content-type": "video/mp4"},
            content=b"ab",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://cosplay3x.com",))
        response = await http.open_stream(
            "https://cosplay3x.com/a.mp4", headers={"Range": "bytes=0-1"}
        )
        body = b"".join([chunk async for chunk in response.aiter_bytes()])
        await response.aclose()
        assert (response.status_code, body) == (206, b"ab")
        assert response.headers["content-range"] == "bytes 0-1/10"
        with pytest.raises(OutboundUrlError):
            await http.open_stream("https://evil.example/a.mp4")

    assert seen == ["bytes=0-1"]


@pytest.mark.anyio
async def test_download_to_streams_to_disk_and_caps_the_size(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "10"}, content=b"0123456789")

    target = tmp_path / "clip.mp4"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://cosplay3x.com",))
        assert await http.download_to("https://cosplay3x.com/a.mp4", target, max_bytes=10) == 10
        assert target.read_bytes() == b"0123456789"
        with pytest.raises(AssetTooLargeError):
            await http.download_to("https://cosplay3x.com/a.mp4", target, max_bytes=5)


@pytest.mark.anyio
async def test_media_playlist_resolves_a_master_to_its_best_variant() -> None:
    playlists = {
        "https://o.chvideo.online/a/index.m3u8": (
            "#EXT-X-STREAM-INF:BANDWIDTH=800000\nhttps://o.chvideo.online/a/low.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=4000000\nhttps://o.chvideo.online/a/high.m3u8\n"
        ),
        "https://o.chvideo.online/a/low.m3u8": "#EXTINF:2,\nhttps://o.chvideo.online/a/low_1.ts\n",
        "https://o.chvideo.online/a/high.m3u8": "#EXTINF:2,\nhttps://o.chvideo.online/a/high_1.ts\n",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=playlists[str(request.url)])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://o.chvideo.online",))
        text, base = await video.media_playlist(http, "https://o.chvideo.online/a/index.m3u8")
        segments = await video.resolve_segments(http, "https://o.chvideo.online/a/index.m3u8")

    assert base == "https://o.chvideo.online/a/high.m3u8"
    assert "high_1.ts" in text
    assert segments == ["https://o.chvideo.online/a/high_1.ts"]


@pytest.mark.anyio
async def test_media_playlist_rejects_encrypted_streams() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text='#EXT-X-KEY:METHOD=AES-128,URI="k.key"\n#EXTINF:2,\nseg.ts\n'
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://o.chvideo.online",))
        with pytest.raises(video.VideoError, match="encrypted"):
            await video.media_playlist(http, "https://o.chvideo.online/a/index.m3u8")


@pytest.mark.anyio
async def test_save_gallery_video_streams_a_direct_mp4_to_disk(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"clip")

    gallery = Gallery(
        source="cosplay3x",
        title="Umeko J",
        path="/umeko-j/",
        url="https://cosplay3x.com/umeko-j/",
        image_urls=[],
        video_assets=[VideoAsset(url="https://cosplay3x.com/a.mp4", kind="mp4")],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://cosplay3x.com",))
        download = await save_gallery_video(http, gallery, 0, tmp_path)

    assert await asyncio.to_thread(Path(download.file_path).read_bytes) == b"clip"
    assert (download.file_size, download.segment_count, download.mime_type) == (4, 1, "video/mp4")


@pytest.mark.anyio
async def test_save_gallery_video_keeps_a_non_mp4_container_honest(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"webm-bytes")

    gallery = Gallery(
        source="cosblay",
        title="Clip",
        path="/178824.html",
        url="https://cosblay.com/178824.html",
        image_urls=[],
        video_assets=[VideoAsset(url="https://cosblay.com/a.webm", kind="mp4")],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://cosblay.com",))
        download = await save_gallery_video(http, gallery, 0, tmp_path)

    assert download.file_path.endswith(".webm")
    assert download.mime_type == "video/webm"


@pytest.mark.anyio
async def test_save_gallery_video_resolves_an_hls_playlist_before_downloading(
    tmp_path, monkeypatch
) -> None:
    calls: list[list[str]] = []

    async def fake_download_stream(http, segments, output_dir, filename, *, headers=None):
        calls.append(list(segments))
        target = output_dir / filename
        await asyncio.to_thread(target.write_bytes, b"joined")
        return video.VideoResult(
            file_path=str(target), file_size=6, mime_type="video/mp2t", segment_count=len(segments)
        )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("index.m3u8"):
            return httpx.Response(
                200,
                text="#EXTM3U\n#EXTINF:2,\nhttps://o.chvideo.online/a/seg_1.ts\n",
            )
        return httpx.Response(404)

    monkeypatch.setattr(video, "download_stream", fake_download_stream)
    gallery = Gallery(
        source="chinesehottie",
        title="Video",
        path="/video/clip123",
        url="https://www.chinesehottie.com/blog/archives/1?type=cv",
        image_urls=[],
        video_assets=[VideoAsset(url="https://o.chvideo.online/a/index.m3u8", kind="hls")],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = Http(client, allowed_hosts=("https://o.chvideo.online",))
        download = await save_gallery_video(http, gallery, 0, tmp_path)

    assert calls == [["https://o.chvideo.online/a/seg_1.ts"]]
    assert download.file_path.endswith("clip123-0.mp4")
    assert download.segment_count == 1


@pytest.mark.anyio
async def test_save_gallery_video_rejects_galleries_without_assets(tmp_path) -> None:
    gallery = Gallery(
        source="cosplaytele",
        title="No video",
        path="/no-video/",
        url="https://cosplaytele.com/no-video/",
        image_urls=[],
        has_video=True,
    )
    async with httpx.AsyncClient() as client:
        with pytest.raises(SourceError, match="no downloadable video"):
            await save_gallery_video(Http(client), gallery, 0, tmp_path)

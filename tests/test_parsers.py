import json

import httpx
import pytest
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from cosplaytele_mcp.ai import apply_ai_filter, looks_like_ai
from cosplaytele_mcp.htmlutil import (
    download_urls_from_html,
    host_key,
    looks_like_video,
    normalize_path,
    slugify,
)
from cosplaytele_mcp.http import Http
from cosplaytele_mcp.models import (
    ListingItem,
    ListingPage,
    SearchHit,
    VideoAsset,
    needed_images,
    window_images,
)
from cosplaytele_mcp.service import interleave_hits
from cosplaytele_mcp.sources import SourceError, SourceRegistry, everia, source_allowed_hosts
from cosplaytele_mcp.sources.baobua import BaoBuaSource
from cosplaytele_mcp.sources.beauty3600000 import Beauty3600000Source
from cosplaytele_mcp.sources.buondua import BuonDuaSource
from cosplaytele_mcp.sources.chinesehottie import ChineseHottieSource
from cosplaytele_mcp.sources.cosblay import CosblaySource
from cosplaytele_mcp.sources.cosplay3x import Cosplay3XSource
from cosplaytele_mcp.sources.cosplaytele import CATEGORIES, CosplayTeleSource
from cosplaytele_mcp.sources.coswives import (
    CosWivesSource,
    first_object_with_key,
    flight_document,
    json_array_after,
)
from cosplaytele_mcp.sources.eightse import EightSeSource
from cosplaytele_mcp.sources.fourkhd import _rewrite_cdn
from cosplaytele_mcp.sources.galleryepic import GalleryEpicSource
from cosplaytele_mcp.sources.hentaicosplay import HentaiCosplaySource
from cosplaytele_mcp.sources.jjcos import JJCOSSource, posts_from_index
from cosplaytele_mcp.sources.kiutaku import KiutakuSource
from cosplaytele_mcp.sources.lovecutes import LoveCutesSource
from cosplaytele_mcp.sources.misskon import MissKonSource
from cosplaytele_mcp.sources.mitaku import MitakuSource
from cosplaytele_mcp.sources.nshens import NshensSource
from cosplaytele_mcp.sources.ososedki import OsosedkiSource
from cosplaytele_mcp.sources.pixibb import PixibbSource
from cosplaytele_mcp.sources.simplycosplay import (
    SimplyCosplaySource,
    _jsonld_gallery,
    _squash_node,
)
from cosplaytele_mcp.sources.wnacg import WnacgSource
from cosplaytele_mcp.sources.xasiat import XasiatSource, looks_like_cosplay
from cosplaytele_mcp.video import cossora_embed_urls
from cosplaytele_mcp.wordpress import listing_from_posts

GALLERY_HTML = """
<html><body>
<h1 class="entry-title">Kisaki Gallery 112 photos and 1 video</h1>
<time class="updated" datetime="2026-09-09T18:22:18+08:00"></time>
<div id="main">
  <a href="https://cosplaytele.com/category/cosplay/">Cosplay</a>
  <a href="https://cosplaytele.com/tag/blue-archive/">Blue Archive</a>
  <a href="https://gofile.io/d/2zFOOMkn">Download</a>
</div>
<div class="gallery">
  <figure class="gallery-item"><img src="https://cosplaytele.com/wp-content/uploads/a.webp"></figure>
  <figure class="gallery-item"><img src="https://cosplaytele.com/wp-content/uploads/b.webp"></figure>
</div>
<iframe src="https://cossora.stream/embed/c52eff92-b996-4c30-9f54-1c7ddf5b3a57"></iframe>
</body></html>
"""

HC_LISTING_HTML = """
<html><body>
<div class="image-list-item">
  <a href="/image/aqua-birthday-bunny/">
    <img src="https://static.example/upload/p=160x200/22.webp">
  </a>
  <div class="image-list-item-title">Aqua</div>
</div>
<div class="wp-pagenavi"><a rel="next" href="/ranking/page/2/">2</a></div>
</body></html>
"""


def test_looks_like_ai() -> None:
    assert looks_like_ai(title="AI Art – Anime Girl 81 – Luo Li")
    assert looks_like_ai(title="Aqua Birthday Bunny (AI Generated)")
    assert looks_like_ai(title="Taylor Swift ai-generated Kansas City Chiefs")
    assert looks_like_ai(path="/image/aqua-birthday-bunny-ai-generated/")
    assert looks_like_ai(tags=["ai-art"])
    assert looks_like_ai(tags=["AI Enhanced"])
    assert not looks_like_ai(title="Ai Yamada 山田あい, 週プレ Photo Book")
    assert not looks_like_ai(title="Ai Hoshino")
    assert not looks_like_ai(title="咬一口兔娘ovo cosplay Ryuuge Kisaki")


def test_normalize_path_accepts_url_and_relative() -> None:
    base = "https://cosplaytele.com"
    assert normalize_path("https://cosplaytele.com/ryuuge-kisaki-4/", base) == "/ryuuge-kisaki-4/"
    assert normalize_path("ryuuge-kisaki-4/", base) == "/ryuuge-kisaki-4/"


def test_normalize_path_rejects_other_host() -> None:
    with pytest.raises(ValueError, match="does not belong"):
        normalize_path("https://example.com/x", "https://cosplaytele.com")


def test_normalize_path_rejects_disguised_absolute_url() -> None:
    with pytest.raises(ValueError, match="absolute URL"):
        normalize_path("/http://127.0.0.1:8080/demo", "https://cosplaytele.com")


def test_normalize_path_accepts_language_subdomain() -> None:
    base = "https://hentai-cosplay-xxx.com"
    assert normalize_path("https://ja.hentai-cosplay-xxx.com/image/aqua/", base) == "/image/aqua/"


def test_apply_ai_filter_drops_marked_items() -> None:
    page = ListingPage(
        source="cosplaytele",
        page=1,
        has_next_page=False,
        items=[
            ListingItem(title="Kisaki", path="/kisaki/", url="https://cosplaytele.com/kisaki/"),
            ListingItem(
                title="AI Art – Girl",
                path="/ai-art-girl/",
                url="https://cosplaytele.com/ai-art-girl/",
            ),
        ],
    )
    filtered = apply_ai_filter(page, exclude_ai=True)
    assert [item.title for item in filtered.items] == ["Kisaki"]
    kept = apply_ai_filter(page, exclude_ai=False)
    assert [item.is_ai for item in kept.items] == [False, True]


def test_cosplaytele_gallery_images() -> None:
    source = CosplayTeleSource(http=None)  # type: ignore[arg-type]
    gallery = HTMLParser(GALLERY_HTML)
    images = source._gallery_images(gallery)
    assert images == [
        "https://cosplaytele.com/wp-content/uploads/a.webp",
        "https://cosplaytele.com/wp-content/uploads/b.webp",
    ]
    assert source._tags(gallery) == ["Cosplay", "Blue Archive"]
    html = gallery.html or ""
    assert download_urls_from_html(html) == ["https://gofile.io/d/2zFOOMkn"]
    assert looks_like_video(title="Kisaki Gallery 112 photos and 1 video", html=html)
    window = source.make_gallery(
        title="Kisaki Gallery",
        path="/kisaki/",
        url="https://cosplaytele.com/kisaki/",
        images=images,
        offset=0,
        limit=1,
        tags=source._tags(gallery),
    )
    assert window.image_count == 2
    assert window.image_urls == images[:1]
    assert [asset.url for asset in window.image_assets] == images[:1]
    assert window.image_assets[0].headers == {}
    assert window.has_more_images is True
    meta = source.make_gallery(
        title="Kisaki Gallery",
        path="/kisaki/",
        url="https://cosplaytele.com/kisaki/",
        images=images,
        offset=0,
        limit=0,
    )
    assert meta.image_urls == []
    assert meta.image_assets == []
    assert meta.image_count == 2


def test_hentaicosplay_image_assets_include_hotlink_headers() -> None:
    source = HentaiCosplaySource(http=None)  # type: ignore[arg-type]
    gallery = source.make_gallery(
        title="Probe",
        path="/image/probe/",
        url="https://hentai-cosplay-xxx.com/image/probe/",
        images=["https://static17.hentai-cosplay-xxx.com/upload/probe.webp"],
    )
    assert gallery.image_assets[0].headers["Referer"] == "https://hentai-cosplay-xxx.com/"
    assert "Mozilla/5.0" in gallery.image_assets[0].headers["User-Agent"]


def test_hentaicosplay_title_from_og() -> None:
    source = HentaiCosplaySource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <html><head>
          <title>Aqua Birthday Bunny (AI Generated) - Hentai Cosplay</title>
          <meta property="og:title" content="Aqua Birthday Bunny (AI Generated) - Hentai Cosplay">
        </head>
        <body><h1 id="site_title">Hentai Cosplay</h1><h2>Aqua Birthday Bunny (AI Generated)</h2></body></html>
        """
    )
    assert source._title(document) == "Aqua Birthday Bunny (AI Generated)"


def test_cosplaytele_known_categories() -> None:
    assert "nude" not in CATEGORIES
    assert "no-nude" not in CATEGORIES
    assert "video-cosplay" in CATEGORIES
    assert "free-style" in CATEGORIES


def test_hentaicosplay_ranking_url() -> None:
    source = HentaiCosplaySource(http=None)  # type: ignore[arg-type]
    assert source._ranking_url(1, None, None).endswith("/ranking/page/1/")
    assert source._ranking_url(2, "like", "day").endswith("/ranking-like/type/day/page/2/")
    with pytest.raises(SourceError, match="period"):
        source._ranking_url(1, "like", "last7days")


def test_cosplaytele_html_listing_items() -> None:
    source = CosplayTeleSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <div id="post-list">
          <div class="col post-item">
            <div class="box-image">
              <a href="https://cosplaytele.com/ryuuge-kisaki-4/" class="plain"
                 aria-label="Yaokoututu cosplay Ryuuge Kisaki &#8211; Blue Archive"></a>
              <img src="https://cosplaytele.com/cover.webp" class="wp-post-image">
            </div>
            <div class="overlay-icon"><i class="icon-play"></i></div>
            <h5 class="post-title"><a href="https://cosplaytele.com/ryuuge-kisaki-4/">
              Yaokoututu cosplay Ryuuge Kisaki &#8211; Blue Archive
            </a></h5>
          </div>
          <div class="col post-item">
            <h5 class="post-title"><a href="https://cosplaytele.com/ai-art-girl/">
              AI Art – Anime Girl
            </a></h5>
          </div>
        </div>
        """
    )
    items = source._items(document)
    assert [item.path for item in items] == [
        "/ryuuge-kisaki-4/",
        "/ai-art-girl/",
    ]
    assert "Kisaki" in items[0].title
    assert items[0].thumbnail_url == "https://cosplaytele.com/cover.webp"
    assert items[0].has_video is True
    assert items[0].is_ai is False
    assert items[1].is_ai is True


def test_cosplaytele_popular_items_use_footer_widget() -> None:
    source = CosplayTeleSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <div id="post-list">
          <div class="col post-item">
            <h5 class="post-title"><a href="https://cosplaytele.com/latest/">Latest</a></h5>
          </div>
        </div>
        <div class="footer-widgets">
          <div id="row-1" class="slider">
            <div class="col post-item">
              <p class="cat-label tag-label">Cosplay Nude Shenhe</p>
              <h5 class="post-title"><a href="https://cosplaytele.com/popular/">Popular</a></h5>
            </div>
          </div>
        </div>
        """
    )
    items = source._popular_items(document)
    assert [item.path for item in items] == ["/popular/"]
    assert items[0].tags == ["Cosplay Nude Shenhe"]


def test_hentaicosplay_mobile_item() -> None:
    source = HentaiCosplaySource(http=None)  # type: ignore[arg-type]
    node = HTMLParser(
        """
        <ul id="entry_list">
          <li>
            <a href="/image/hanasaru-aqua/">
              <img src="https://static.example/8.webp" alt="Hanasaru - Aqua">
              <span class="posted">2026/09/08</span>
              <span>Hanasaru - Aqua</span>
            </a>
          </li>
        </ul>
        """
    ).css_first("#entry_list a")
    item = source._mobile_item(node)
    assert item is not None
    assert item.path == "/image/hanasaru-aqua/"
    assert item.title == "Hanasaru - Aqua"
    assert item.published_at == "2026-09-08"


def test_hentaicosplay_desktop_item() -> None:
    source = HentaiCosplaySource(http=None)  # type: ignore[arg-type]
    node = HTMLParser(HC_LISTING_HTML).css_first("div.image-list-item")
    item = source._desktop_item(node)
    assert item is not None
    assert item.path == "/image/aqua-birthday-bunny/"
    assert item.title == "Aqua"


def test_ososedki_album_id() -> None:
    source = OsosedkiSource(http=None)  # type: ignore[arg-type]
    assert source._album_id("/photos/-10000001_10016121") == "-10000001_10016121"
    assert source._album_id("-10000001_10016121") == "-10000001_10016121"


def test_window_images() -> None:
    urls = ["a", "b", "c"]
    assert window_images(urls, offset=0, limit=2) == (["a", "b"], 3, 0, True)
    assert window_images(urls, offset=0, limit=0) == ([], 3, 0, True)
    assert window_images(urls, offset=0, limit=None) == (["a", "b", "c"], 3, 0, False)
    assert window_images(urls, offset=2, limit=2) == (["c"], 3, 2, False)
    assert window_images(
        ["a", "b"],
        offset=0,
        limit=20,
        complete=False,
        has_more=True,
    ) == (["a", "b"], None, 0, True)
    assert window_images(
        ["a", "b"],
        offset=0,
        limit=20,
        complete=False,
        has_more=False,
    ) == (["a", "b"], 2, 0, False)
    assert needed_images(10, 20) == 30
    assert needed_images(0, 0) == 0
    assert needed_images(5, None) is None


def test_host_key_and_slugify() -> None:
    assert host_key("https://www.4khd.com/post") == "4khd.com"
    assert host_key("https://cosplaytele.com/x/") == "cosplaytele.com"
    assert slugify("Blue Archive") == "blue-archive"
    assert slugify("  Kisaki ") == "kisaki"


def test_registry_by_url() -> None:
    registry = SourceRegistry(None)  # type: ignore[arg-type]
    assert registry.by_url("https://cosplaytele.com/ryuuge-kisaki-4/").id == "cosplaytele"
    assert registry.by_url("https://www.4khd.com/foo.html").id == "fourkhd"
    assert registry.by_url("https://ja.hentai-cosplay-xxx.com/image/aqua/").id == "hentaicosplay"
    assert registry.by_url("https://www.lovecutes.com/article/32567/").id == "lovecutes"
    assert registry.by_url("https://www.simply-cosplay.com/sets/eula-abc123/").id == "simplycosplay"
    assert registry.by_url("https://jjcos.com/post/Eula/").id == "jjcos"
    assert registry.by_url("https://buondua.com/tag/cosplay-10688").id == "buondua"
    assert registry.by_url("https://www.xasiat.com/albums/1/eula/").id == "xasiat"
    assert registry.by_url("https://baobua.net/spot/abc.html").id == "baobua"
    assert registry.by_url("https://coswives.com/post/kaneko-eclipse-brown-dust-2").id == "coswives"
    assert registry.by_url("https://cosplay.pixibb.com/tsuki-16-photos/").id == "pixibb"
    assert registry.by_url("https://8se.me/photo/id-6aefd053442dc.html").id == "eightse"
    assert registry.by_url("https://galleryepic.com/en/cosplay/11020").id == "galleryepic"
    with pytest.raises(SourceError, match="No source for host"):
        registry.by_url("https://example.com/x")


def test_source_allowed_hosts_includes_simply_cosplay_cdn() -> None:
    hosts = {host_key(item) for item in source_allowed_hosts()}
    assert "simply-cosplay.com" in hosts
    assert "images.sh-cdn.com" in hosts
    assert "coswives-cdn.b-cdn.net" in hosts


def test_source_allowed_hosts_cover_hotlinked_image_cdns() -> None:
    """These hosts serve gallery images for sources whose base_url differs."""
    hosts = {host_key(item) for item in source_allowed_hosts()}
    assert "reiobox.top" in hosts
    assert "i1.wp.com" in hosts
    assert "blogger.googleusercontent.com" in hosts
    assert "pixibb.com" in hosts
    assert "xchina.io" in hosts
    assert "static.galleryepic.xyz" in hosts


def test_download_urls_and_video_hints() -> None:
    html = """
    <a href="https://gofile.io/d/abc">zip</a>
    <a href="https://t.me/skip">tg</a>
    <iframe src="https://cossora.stream/embed/uuid"></iframe>
    """
    assert download_urls_from_html(html) == ["https://gofile.io/d/abc"]
    assert looks_like_video(title="Kisaki 112 photos and 1 video")
    assert looks_like_video(title="MollyRedWolf – Rin Tohsaka (Video)")
    assert looks_like_video(html=html)
    assert not looks_like_video(title="Kisaki 112 photos")


def test_interleave_hits() -> None:
    def hit(source: str, title: str) -> SearchHit:
        return SearchHit(
            source=source,  # type: ignore[arg-type]
            title=title,
            path=f"/{title}/",
            url=f"https://example.com/{title}/",
        )

    items = interleave_hits(
        [
            [hit("cosplaytele", "a1"), hit("cosplaytele", "a2")],
            [hit("everia", "b1")],
            [hit("cosplaytele", "a1")],
        ]
    )
    assert [item.title for item in items] == ["a1", "b1", "a2"]


def test_listing_from_posts_includes_tags_and_date() -> None:
    page = listing_from_posts(
        "cup2d",
        1,
        [
            {
                "title": {"rendered": "Kisaki"},
                "link": "https://cup2d.com/kisaki/",
                "date": "2026-09-09T12:00:00",
                "content": {
                    "rendered": '<img src="https://cup2d.com/a.webp"><img src="https://cup2d.com/b.webp">'
                },
                "_embedded": {
                    "wp:term": [[{"name": "Blue Archive"}, {"name": "cosplay"}]],
                    "wp:featuredmedia": [{"source_url": "https://cup2d.com/cover.webp"}],
                },
            }
        ],
        False,
    )
    item = page.items[0]
    assert item.tags == ["Blue Archive", "cosplay"]
    assert item.published_at == "2026-09-09"
    assert item.image_count == 2
    assert item.thumbnail_url == "https://cup2d.com/cover.webp"
    assert item.has_video is False


def test_apply_ai_filter_uses_listing_tags() -> None:
    page = ListingPage(
        source="hentaicosplay",
        page=1,
        has_next_page=False,
        items=[
            ListingItem(
                title="Aqua",
                path="/image/aqua/",
                url="https://hentai-cosplay-xxx.com/image/aqua/",
                tags=["ai-generated"],
            )
        ],
    )
    filtered = apply_ai_filter(page, exclude_ai=True)
    assert filtered.items == []


def test_lovecutes_listing_item_uses_original_thumbnail_and_cosplay_marker() -> None:
    source = LoveCutesSource(http=None)  # type: ignore[arg-type]
    node = HTMLParser(
        """
        <article class="excerpt excerpt-c4">
          <a class="imgbox-a" href="/type/6/">Cosplay</a>
          <a class="imgbox-link" href="/article/32567/" title="[cosplay] Kisaki 27P"></a>
          <img class="imgbox-img" src="/static/zde/timg.gif"
               data-original-src="/static/images/cover.jpg">
          <footer><time>2026-09-09</time></footer>
        </article>
        """
    ).css_first("article")
    item = source._listing_item(node, require_cosplay=True)
    assert item is not None
    assert item.path == "/article/32567/"
    assert item.thumbnail_url == "https://www.lovecutes.com/static/images/cover.jpg"
    assert item.image_count == 27
    assert item.published_at == "2026-09-09"


def test_lovecutes_listing_excludes_non_cosplay_search_results() -> None:
    source = LoveCutesSource(http=None)  # type: ignore[arg-type]
    node = HTMLParser(
        '<article class="excerpt"><a class="imgbox-link" href="/article/1/" title="Other"></a></article>'
    ).css_first("article")
    assert source._listing_item(node, require_cosplay=True) is None


def test_lovecutes_article_pagination_and_image_window() -> None:
    source = LoveCutesSource(http=None)  # type: ignore[arg-type]
    html = """
      <h1 class="focusbox-title">Kisaki 27P</h1>
      <script>const paginationData = {"current_page": 1, "total_pages": 3};</script>
      <div class="image-container">
        <img class="item-image__img" src="/static/images/001.jpg">
        <img class="item-image__img" src="/static/zde/timg.gif" data-src="/static/images/002.jpg">
      </div>
    """
    document = HTMLParser(html)
    assert source._total_pages(html) == 3
    assert source._known_count("Kisaki 27P", html) == 27
    assert source._page_images(document) == [
        "https://www.lovecutes.com/static/images/001.jpg",
        "https://www.lovecutes.com/static/images/002.jpg",
    ]


def test_simplycosplay_listing_cards() -> None:
    source = SimplyCosplaySource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <div class="grid">
          <a class="th pu-reader-trigger" href="/sets/albedo-utpas1gm">
            <div class="im">
              <img src="https://images.sh-cdn.com/cosplay/73/484-480.webp"
                   srcset="https://images.sh-cdn.com/cosplay/73/484-480.webp 480w,
                           https://images.sh-cdn.com/cosplay/73/484-1440.webp 1440w"/>
              <span class="n"><span class="ms">photo_library</span>8</span>
            </div>
            <div class="info">
              <h3><b>Albedo</b>: <!-- -->Sovereign of the Black Hall</h3>
              <span class="who"><span class="nm">Mei Sato</span></span>
              <span class="mt"><span><span class="ms">visibility</span>750</span><span class="d">4d</span></span>
            </div>
          </a>
          <a class="th" href="/personas/mei-sato">Persona link</a>
        </div>
        """
    )
    items = source._items(document)
    assert [item.path for item in items] == ["/sets/albedo-utpas1gm"]
    assert items[0].title == "Albedo: Sovereign of the Black Hall"
    assert items[0].url == "https://www.simply-cosplay.com/sets/albedo-utpas1gm"
    assert items[0].thumbnail_url == "https://images.sh-cdn.com/cosplay/73/484-1440.webp"
    assert items[0].image_count == 8
    assert source._sets_url(1, sort="hot") == "https://www.simply-cosplay.com/sets?sort=hot"
    assert source._sets_url(2) == "https://www.simply-cosplay.com/sets?page=2"


def test_simplycosplay_gallery_uses_film_with_jsonld_fallback() -> None:
    source = SimplyCosplaySource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"ImageGallery",
         "name":"Sovereign of the Black Hall",
         "image":["https://images.sh-cdn.com/cosplay/73/484-1440.webp"]}
        </script>
        <div class="film">
          <a class="on" href="?m=1"><img src="https://images.sh-cdn.com/cosplay/73/484-480.webp"
            srcset="https://images.sh-cdn.com/cosplay/73/484-480.webp 480w,
                    https://images.sh-cdn.com/cosplay/73/484-1440.webp 1440w"/></a>
          <a class="f" href="?m=2"><img src="https://images.sh-cdn.com/cosplay/73/485-480.webp"
            srcset="https://images.sh-cdn.com/cosplay/73/485-480.webp 480w,
                    https://images.sh-cdn.com/cosplay/73/485-1440.webp 1440w"/></a>
        </div>
        <h1><span>Albedo</span> · Sovereign of the Black Hall</h1>
        <div class="wtags" data-testid="set-tags">
          <a class="k" href="/tags/cosplay">cosplay</a>
          <a class="k" href="/tags/horns">horns</a>
        </div>
        """
    )
    assert source._gallery_images(document, {}) == [
        "https://images.sh-cdn.com/cosplay/73/484-1440.webp",
        "https://images.sh-cdn.com/cosplay/73/485-1440.webp",
    ]
    assert source._tags(document) == ["cosplay", "horns"]
    assert _squash_node(document.css_first("h1")) == "Albedo · Sovereign of the Black Hall"
    assert _jsonld_gallery(document)["name"] == "Sovereign of the Black Hall"

    without_film = HTMLParser(
        """
        <script type="application/ld+json">
        {"@type":"ImageGallery","name":"Set",
         "image":["https://images.sh-cdn.com/cosplay/1/1-1440.webp",
                  "https://images.sh-cdn.com/cosplay/1/2-1440.webp"]}
        </script>
        """
    )
    jsonld = _jsonld_gallery(without_film)
    assert source._gallery_images(without_film, jsonld) == [
        "https://images.sh-cdn.com/cosplay/1/1-1440.webp",
        "https://images.sh-cdn.com/cosplay/1/2-1440.webp",
    ]


def test_jjcos_listing_and_gallery_images() -> None:
    source = JJCOSSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <article class="custom-article">
          <figure class="img-box">
            <a href="https://jjcos.com/post/Cosplay Eula/">
              <img src="https://i1.wp.com/example/cover.webp">
            </a>
            <span class="breadcrumb-item date-overlay">2025-12-26</span>
          </figure>
          <a href="https://jjcos.com/tag/HSQ2151O0wZ/" class="tag"> #Cosplay </a>
          <h3 class="fh5co-article-title">
            <a href="https://jjcos.com/post/Cosplay Eula/">Cosplay Eula</a>
          </h3>
        </article>
        """
    )
    item = source.listing_items(document)[0]
    assert item.path == "/post/Cosplay%20Eula/"
    assert item.tags == ["Cosplay"]
    assert item.published_at == "2025-12-26"
    gallery = HTMLParser(
        """
        <h1 class="fh5co-article-title">Cosplay Eula - JJCOS</h1>
        <div id="post-content">
          <img src="https://i1.wp.com/example/1.webp">
          <img src="https://i1.wp.com/example/2.webp">
        </div>
        <img src="https://jjcos.com/images/avatar.png">
        """
    )
    assert source._page_images(gallery) == [
        "https://i1.wp.com/example/1.webp",
        "https://i1.wp.com/example/2.webp",
    ]


def test_xasiat_listing_and_get_image_urls() -> None:
    source = XasiatSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <div class="list-albums">
          <div class="item">
            <a href="https://www.xasiat.com/albums/37440/eula/" title="[Cosplay] Eula [69P24V]">
              <img class="thumb lazy-load" data-original="https://pic.example/preview.jpg">
              <strong class="title">[Cosplay] Eula [69P24V]</strong>
              <div class="photos">69 photos</div>
            </a>
          </div>
        </div>
        """
    )
    item = source.listing_items(document)[0]
    assert item.path == "/albums/37440/eula/"
    assert item.image_count == 69
    assert item.has_video is True
    gallery = HTMLParser(
        """
        <a href="https://www.xasiat.com/get_image/2/abc/sources/1.jpg/?i-acctoken=tok" class="item">
          <img class="thumb">
        </a>
        <a href="/albums/categories/cosplay/">Cosplay</a>
        """
    )
    assert source._page_images(gallery) == [
        "https://www.xasiat.com/get_image/2/abc/sources/1.jpg/?i-acctoken=tok"
    ]


def test_baobua_listing_and_fullsize_images() -> None:
    source = BaoBuaSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <link rel="next" href="https://baobua.net/category/Cosplay?page=2">
        <div class="thumb-view">
          <a href="/spot/abc.html" title="Sexy Dust Hunter">
            <img class="play_img" src="/privid2/play_m.png">
            <img class="xld" src="https://blogger.googleusercontent.com/img/s320/cover.jpg">
          </a>
        </div>
        """
    )
    item = source.listing_items(document)[0]
    assert item.path == "/spot/abc.html"
    assert item.title == "Sexy Dust Hunter"
    gallery = HTMLParser(
        """
        <title>BaoBua.Net: Sexy Dust Hunter | Page 1/2</title>
        <img src="https://blogger.googleusercontent.com/img/b/xxx/s0/Horny_Maid%20(1).jpg">
        <img src="https://blogger.googleusercontent.com/img/b/xxx/s320/sidebar.jpg">
        <script>var initRelated= { tag: ["Cosplay","maid"] };</script>
        <a class="page-numbers" href="/spot/abc.html?page=2">Next ></a>
        """
    )
    assert source._title(gallery) == "Sexy Dust Hunter"
    assert source._page_images(gallery) == [
        "https://blogger.googleusercontent.com/img/b/xxx/s0/Horny_Maid%20(1).jpg"
    ]
    assert source._tags(gallery.html or "") == ["Cosplay", "maid"]
    assert source._next_page(gallery, "https://baobua.net/spot/abc.html") == (
        "https://baobua.net/spot/abc.html?page=2"
    )


def test_buondua_defaults_to_the_cosplay_tag() -> None:
    source = BuonDuaSource(http=None)  # type: ignore[arg-type]
    assert source.id == "buondua"
    assert source.supports_latest is False
    assert source._tag_url("cosplay-10688", 1) == "https://buondua.com/tag/cosplay-10688"
    assert source._tag_url("cosplay-10688", 2) == "https://buondua.com/tag/cosplay-10688?start=20"


def test_simplycosplay_rejects_non_set_paths_and_categories() -> None:
    source = SimplyCosplaySource(http=None)  # type: ignore[arg-type]
    assert source.category_names == ()
    assert source._set_path("/sets/albedo-utpas1gm") == "/sets/albedo-utpas1gm"
    assert source._set_path("/sets/albedo-utpas1gm?m=2") == "/sets/albedo-utpas1gm?m=2"
    with pytest.raises(SourceError, match="not a set"):
        source._set_path("/personas/mei-sato")
    with pytest.raises(SourceError, match="not a set"):
        source._set_path("/sets")
    with pytest.raises(SourceError, match="no category listings"):
        source._reject_category("gallery")


def test_jjcos_index_requires_posts_and_matches_tags() -> None:
    with pytest.raises(SourceError, match="missing posts"):
        posts_from_index({"status": "ok"})
    with pytest.raises(SourceError, match="not a list"):
        posts_from_index({"posts": {"title": "nope"}})
    posts = posts_from_index(
        {
            "posts": [
                {"title": "Portrait", "link": "/post/portrait/", "tags": ["Cosplay"]},
                {"title": "Selfie", "link": "/post/selfie/", "tags": ["gravure"]},
                {"title": "Eula Cosplay", "link": "/post/eula/"},
            ]
        }
    )
    assert [post["title"] for post in posts] == ["Portrait", "Eula Cosplay"]
    assert "cosplay" in posts[0]["haystack"]


def test_xasiat_search_category_filters_cosplay() -> None:
    source = XasiatSource(http=None)  # type: ignore[arg-type]
    assert looks_like_cosplay("[Cosplay] Eula", "/albums/1/eula/")
    assert not looks_like_cosplay("Gravure set", "/albums/2/gravure/")
    assert source._require_search_category(None) is None
    assert source._require_search_category("Cosplay") == "cosplay"
    with pytest.raises(SourceError, match="only supports the cosplay category"):
        source._require_search_category("gravure")


@pytest.mark.anyio
async def test_xasiat_requests_carry_cloudflare_client_hints() -> None:
    """Cloudflare answers 403 unless the client hints match the User-Agent."""
    seen: list[httpx.Request] = []
    gallery_html = """
    <h1 class="entry-title">[Cosplay] Eula [69P]</h1>
    <a href="https://www.xasiat.com/get_image/2/abc/sources/1.jpg/?i-acctoken=tok" class="item">
      <img class="thumb">
    </a>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "get_block" in str(request.url):
            return httpx.Response(200, text="<div class='list-albums'></div>")
        return httpx.Response(200, text=gallery_html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = XasiatSource(Http(client))
        await source.popular(1)
        gallery = await source.gallery("/albums/37688/eula/")

    assert len(seen) == 2
    for request in seen:
        assert request.headers["Sec-CH-UA-Mobile"] == "?1"
        assert request.headers["Sec-CH-UA-Platform"] == '"Android"'
        assert request.headers["Sec-CH-UA"]
    assert gallery.image_assets[0].headers["Sec-CH-UA"]
    assert gallery.image_assets[0].headers["Referer"] == "https://www.xasiat.com/"


def test_baobua_search_stays_on_the_site_query_string() -> None:
    source = BaoBuaSource(http=None)  # type: ignore[arg-type]
    assert source._search_url("eula", 1) == "https://baobua.net/?s=eula"
    assert source._search_url("eula", 2) == "https://baobua.net/?s=eula&page=2"


def test_buondua_parses_listing_and_gallery_html() -> None:
    listing_html = """
    <div class="items-row">
      <a class="item-link" href="/eula-cosplay-1/">
        <img src="https://buondua.com/thumb.webp">
        <h2>Eula Cosplay</h2>
      </a>
    </div>
    """
    kiutaku = KiutakuSource(http=None)  # type: ignore[arg-type]
    buondua = BuonDuaSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(listing_html)
    assert kiutaku.listing_items(document) == []
    item = buondua.listing_items(document)[0]
    assert item.path == "/eula-cosplay-1/"
    assert item.title == "Eula Cosplay"
    assert item.thumbnail_url == "https://buondua.com/thumb.webp"
    gallery = HTMLParser(
        """
        <div class="article-header">Eula Cosplay - (Page 1 / 2)</div>
        <div class="article-fulltext">
          <img src="https://buondua.com/1.webp">
          <img src="https://buondua.com/2.webp">
        </div>
        """
    )
    assert buondua._gallery_title(gallery) == "Eula Cosplay"
    assert buondua._page_images(gallery) == [
        "https://buondua.com/1.webp",
        "https://buondua.com/2.webp",
    ]


def _coswives_page(*chunks: str) -> str:
    return "".join(
        f"<script>self.__next_f.push([1,{json.dumps(chunk)}])</script>" for chunk in chunks
    )


def test_coswives_flight_document_and_json_arrays() -> None:
    html = _coswives_page(
        '1:{"posts":[{"slug":"eula","title":"Eula"},',
        '{"slug":"kisaki","title":"Kisaki"}],"totalPages":9}',
    )
    flight = flight_document(html)
    assert json_array_after(flight, "posts") == [
        {"slug": "eula", "title": "Eula"},
        {"slug": "kisaki", "title": "Kisaki"},
    ]
    assert flight.count('"totalPages":9') == 1
    assert first_object_with_key(flight, "slug") == {"slug": "eula", "title": "Eula"}
    assert json_array_after(flight, "missing") == []


def test_coswives_listing_item_from_post() -> None:
    source = CosWivesSource(http=None)  # type: ignore[arg-type]
    item = source._listing_item(
        {
            "slug": "kaneko-eclipse-brown-dust-2",
            "title": "Kaneko - Eclipse Brown Dust 2",
            "tags": ["Cosplay", "Game"],
            "thumbnail_url": "https://coswives-cdn.b-cdn.net/cover.webp?width=450&quality=80",
            "created_at": "2026-11-08T14:19:10.030Z",
            "download_desc": "48 photos\n*40 MB*\nPassword: *COSWIVES*",
            "is_full_video": False,
        }
    )
    assert item is not None
    assert item.path == "/post/kaneko-eclipse-brown-dust-2"
    assert item.url == "https://coswives.com/post/kaneko-eclipse-brown-dust-2"
    assert item.published_at == "2026-11-08"
    assert item.image_count == 48
    assert item.has_video is False
    assert item.tags == ["Cosplay", "Game"]
    assert item.thumbnail_url.startswith("https://coswives-cdn.b-cdn.net/")


@pytest.mark.anyio
async def test_coswives_gallery_uses_fullsize_images_and_referer() -> None:
    flight = (
        '45:{"post":{"slug":"eula","title":"Eula Cosplay","tags":["Cosplay"],'
        '"is_full_video":false,"video_preview_url":null},"imagesArray":'
        '["https://coswives-cdn.b-cdn.net/collections/eula/webp/001.webp",'
        '"https://coswives-cdn.b-cdn.net/collections/eula/webp/002.webp"],'
        '"links":[{"url":"https://coswives.site/abc"}]}'
    )
    html = (
        "<html><body><h1>Eula Cosplay</h1>"
        '<a href="/?tag=Cosplay">Cosplay</a>'
        '<a href="/?tag=Game">Game</a>' + _coswives_page(flight) + "</body></html>"
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport) as client:
        source = CosWivesSource(Http(client))
        gallery = await source.gallery("/post/eula", limit=1)
    assert gallery.title == "Eula Cosplay"
    assert gallery.tags == ["Cosplay", "Game"]
    assert gallery.image_count == 2
    assert gallery.image_urls == ["https://coswives-cdn.b-cdn.net/collections/eula/webp/001.webp"]
    assert gallery.has_more_images is True
    assert gallery.image_assets[0].headers == {"Referer": "https://coswives.com/"}
    assert gallery.download_urls == ["https://coswives.site/abc"]


@pytest.mark.anyio
async def test_coswives_popular_is_a_single_ranking_page() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text=_coswives_page('1:{"popularPosts":[]}'))

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        source = CosWivesSource(Http(client))
        first = await source.popular(1)
        second = await source.popular(2)
    assert first.items == []
    assert second.items == []
    assert seen == ["https://coswives.com/popular"]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_misskon_latest_browses_the_cosplay_tag() -> None:
    seen: list[str] = []
    post_entry = {
        "title": {"rendered": "Coser@Eula"},
        "link": "https://misskon.com/123-eula/",
        "date": "2026-09-01T00:00:00",
        "content": {"rendered": "<img src='https://misskon.com/a.webp'>"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if "/wp-json/wp/v2/categories" in url:
            return httpx.Response(200, json=[])
        if "/wp-json/wp/v2/tags" in url:
            return httpx.Response(200, json=[{"id": 353, "slug": "cosplay"}])
        return httpx.Response(200, json=[post_entry], headers={"x-wp-totalpages": "1"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://misskon.com") as client:
        source = MissKonSource(Http(client))
        page = await source.latest(1)

    assert [item.path for item in page.items] == ["/123-eula/"]
    posts_call = next(url for url in seen if "/wp-json/wp/v2/posts" in url)
    assert "tags=353" in posts_call
    assert "categories=" not in posts_call
    assert not any(url.endswith("/tag/cosplay/") for url in seen)


@pytest.mark.anyio
async def test_beauty3600000_listing_ignores_image_bookmark_anchor() -> None:
    html = """
    <article id="post-1">
      <a href="https://3600000.xyz/cosplay-aqua/" rel="bookmark">
        <img src="https://3600000.xyz/cover.webp">
      </a>
      <header class="entry-header">
        <h2 class="entry-title">
          <a href="https://3600000.xyz/cosplay-aqua/" rel="bookmark">Cosplay Aqua</a>
        </h2>
      </header>
    </article>
    """
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport, base_url="https://3600000.xyz") as client:
        source = Beauty3600000Source(Http(client))
        page = await source.popular(1)
    assert [item.path for item in page.items] == ["/cosplay-aqua/"]
    assert page.items[0].title == "Cosplay Aqua"
    assert page.items[0].thumbnail_url == "https://3600000.xyz/cover.webp"


@pytest.mark.anyio
async def test_beauty3600000_popular_uses_the_tag_archive() -> None:
    """/category/cosplay/ is served empty, so popular reads the tag archive."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text="<html></html>")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://3600000.xyz") as client:
        await Beauty3600000Source(Http(client)).popular(2)
    assert requested == ["https://3600000.xyz/tag/cosplay/page/2/"]


@pytest.mark.anyio
async def test_beauty3600000_search_reports_unsupported() -> None:
    source = Beauty3600000Source(http=None)  # type: ignore[arg-type]
    with pytest.raises(SourceError, match="does not support search"):
        await source.search("aqua", 1, None)


@pytest.mark.anyio
async def test_everia_search_uses_one_long_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, object] = {}

    async def fake_fetch(http: Http, url: str, **kwargs: object) -> tuple[list[dict], bool]:
        calls.update(kwargs)
        return [], False

    monkeypatch.setattr(everia, "fetch_wp_posts", fake_fetch)
    source = everia.EveriaSource(http=None)  # type: ignore[arg-type]
    await source.search("rem", 1, None)
    assert calls["timeout"] == everia.SEARCH_TIMEOUT
    assert calls["retry"] is False


@pytest.mark.anyio
async def test_misskon_gallery_uses_rest_content_without_banners() -> None:
    """The themed HTML pages inject a 'Go to page 1' banner; REST is clean."""
    content = (
        "<img src='https://kul.misskon.com/a.webp'>"
        "<img src='https://kul.misskon.com/b.webp'>"
        "<img src='https://misskon.com/media/2024/06/dlp1.gif'>"
    )
    post = {
        "slug": "123-eula",
        "title": {"rendered": "Coser@Eula 40 photos"},
        "link": "https://misskon.com/123-eula/",
        "date": "2026-11-06T00:00:00",
        "content": {"rendered": content},
        "_embedded": {"wp:term": [[{"name": "Cosplay"}]]},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/wp-json/wp/v2/posts" in str(request.url)
        assert "slug=123-eula" in str(request.url)
        return httpx.Response(200, json=[post])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gallery = await MissKonSource(Http(client)).gallery("/123-eula/", limit=20)
    assert gallery.image_count == 2
    assert gallery.image_urls == [
        "https://kul.misskon.com/a.webp",
        "https://kul.misskon.com/b.webp",
    ]
    assert not any("dlp1.gif" in url for url in gallery.image_urls)
    assert gallery.tags == ["Cosplay"]
    assert gallery.published_at == "2026-11-06"


def test_misskon_page_images_filters_banner() -> None:
    source = MissKonSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(
        """
        <div class="entry">
          <img class="aligncenter" data-src="https://kul.misskon.com/a.webp">
          <img class="aligncenter" src="https://misskon.com/media/2024/06/dlp1.gif">
        </div>
        """
    )
    assert source._page_images(document) == ["https://kul.misskon.com/a.webp"]


def test_fourkhd_rewrite_keeps_fullsize_photon_and_allowlists_it() -> None:
    original = (
        "https://i0.wp.com/pic.4khd.com/-v5tqFe4Qt9A/avAUhSU1iFl/AAAAAAADJlA/"
        "wKnQg7UBBxUhVE6of9tV1CbH8Ew0uNVmQCNcBGAsYHQ/w1300-rw/x.webp?w=1300"
    )
    assert _rewrite_cdn(original, thumbnail=False) == original
    assert _rewrite_cdn(original, thumbnail=True).startswith("https://img.4khd.com/")
    hosts = {host_key(item) for item in source_allowed_hosts()}
    assert "i0.wp.com" in hosts


def test_cosplaytele_gallery_collects_video_assets() -> None:
    source = CosplayTeleSource(http=None)  # type: ignore[arg-type]
    document = HTMLParser(GALLERY_HTML)
    html = document.html or ""
    assert cossora_embed_urls(html) == [
        "https://cossora.stream/embed/c52eff92-b996-4c30-9f54-1c7ddf5b3a57"
    ]
    gallery = source.make_gallery(
        title="Kisaki",
        path="/kisaki/",
        url="https://cosplaytele.com/kisaki/",
        images=["https://cosplaytele.com/a.webp"],
        has_video=True,
        video_assets=[
            VideoAsset(
                url="https://cossora.stream/embed/c52eff92-b996-4c30-9f54-1c7ddf5b3a57",
                headers={"Referer": "https://cosplaytele.com/kisaki/"},
            )
        ],
    )
    assert gallery.video_assets[0].headers["Referer"] == "https://cosplaytele.com/kisaki/"


@pytest.mark.anyio
async def test_kiutaku_gallery_skips_disabled_pagination_links() -> None:
    """Disabled controls use href="javascript:;" and must not be fetched."""
    first = """
    <div class="article-header">Eula Cosplay - (Page 1 / 2)</div>
    <div class="article-fulltext"><img src="https://kiutaku.com/1.webp"></div>
    <nav class="pagination">
      <a href="javascript:;" class="pagination-previous" disabled>Prev</a>
      <a href="/eula?page=2" class="pagination-next">Next</a>
    </nav>
    """
    second = """
    <div class="article-header">Eula Cosplay - (Page 2 / 2)</div>
    <div class="article-fulltext"><img src="https://kiutaku.com/2.webp"></div>
    """
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text=second if "page=2" in str(request.url) else first)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://kiutaku.com") as client:
        gallery = await KiutakuSource(Http(client)).gallery("/eula", limit=10)
    assert gallery.image_urls == ["https://kiutaku.com/1.webp", "https://kiutaku.com/2.webp"]
    assert requested == ["https://kiutaku.com/eula", "https://kiutaku.com/eula?page=2"]


@pytest.mark.anyio
async def test_lovecutes_article_pagination_reads_html_pages() -> None:
    """The ?ajax=1 JSON feed is gone; later pages are ordinary HTML."""
    first = """
    <h1 class="focusbox-title">Kisaki 2P</h1>
    <div class="image-container"><img class="item-image__img" src="/static/images/001.jpg"></div>
    <ul class="pagination"><li><a href="#" data-page="2">2</a></li></ul>
    """
    second = """
    <h1 class="focusbox-title">Kisaki 2P</h1>
    <div class="image-container"><img class="item-image__img" src="/static/images/002.jpg"></div>
    """
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        return httpx.Response(200, text=second if "/page/2/" in url else first)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://www.lovecutes.com"
    ) as client:
        gallery = await LoveCutesSource(Http(client)).gallery("/article/1/", limit=20)
    assert gallery.image_urls == [
        "https://www.lovecutes.com/static/images/001.jpg",
        "https://www.lovecutes.com/static/images/002.jpg",
    ]
    assert not any("ajax=1" in url for url in requested)


@pytest.mark.anyio
async def test_lovecutes_gallery_reads_the_video_object_playlist() -> None:
    """The player markup is script-driven; the JSON-LD VideoObject holds the m3u8."""
    page = """
    <h1 class="focusbox-title">Titanium 106P1V</h1>
    <div class="image-container"><img class="item-image__img" src="/static/images/001.jpg"></div>
    <script type="application/ld+json">
    {"@context": "https://schema.org", "@type": "VideoObject",
     "name": "Titanium", "contentUrl": "https://media.knit.bid/play/abc123.m3u8"}
    </script>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=page)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://www.lovecutes.com"
    ) as client:
        gallery = await LoveCutesSource(Http(client)).gallery("/article/32846/", limit=20)

    assert gallery.has_video is True
    assert [(asset.kind, asset.url) for asset in gallery.video_assets] == [
        ("hls", "https://media.knit.bid/play/abc123.m3u8")
    ]
    assert gallery.video_assets[0].headers == {
        "Referer": "https://www.lovecutes.com/article/32846/"
    }


@pytest.mark.anyio
async def test_misskon_by_tag_prefers_a_wordpress_term() -> None:
    """Listing tags such as "Models" exist as categories, not tag archives."""
    seen: list[str] = []
    post = {
        "title": {"rendered": "Coser@Eula"},
        "link": "https://misskon.com/1-eula/",
        "date": "2026-09-01T00:00:00",
        "content": {"rendered": ""},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if "/wp-json/wp/v2/categories" in url:
            return httpx.Response(200, json=[{"id": 42, "slug": "models"}])
        if "/wp-json/wp/v2/tags" in url:
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[post], headers={"x-wp-totalpages": "1"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://misskon.com") as client:
        page = await MissKonSource(Http(client)).by_tag("Models", 1, exclude_ai=False)
    assert [item.path for item in page.items] == ["/1-eula/"]
    posts_call = next(url for url in seen if "/wp-json/wp/v2/posts" in url)
    assert "categories=42" in posts_call
    assert not any("/tag/models/" in url for url in seen)


@pytest.mark.anyio
async def test_mitaku_video_only_post_returns_a_video_gallery() -> None:
    html = """
    <article>
      <h1>Pufffypink – Boa Hancock (Video)</h1>
      <iframe src="https://videos.example/e/zi2agk68ou76"></iframe>
    </article>
    """
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport, base_url="https://mitaku.net") as client:
        gallery = await MitakuSource(Http(client)).gallery("/ero-cosplay/boa/", limit=20)
    assert gallery.has_video is True
    assert gallery.image_urls == []
    assert gallery.image_count == 0


@pytest.mark.anyio
async def test_ososedki_bare_cosplay_category_opens_the_directory() -> None:
    html = '<a class="card" href="/cosplay/Genshin+Impact">Genshin Impact</a>'
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport, base_url="https://ososedki.com") as client:
        page = await OsosedkiSource(Http(client)).popular(1, category="cosplay")
    assert [item.path for item in page.items] == ["Genshin Impact"]
    assert page.items[0].kind == "directory"
    assert OsosedkiSource.category_names == ("cosplays",)


@pytest.mark.anyio
async def test_jjcos_by_tag_falls_back_to_the_search_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/index.html" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "posts": [
                        {
                            "title": "Cosplay Hokunaimeko 北乃芽子 – Eula Race Queen",
                            "link": "/post/eula/",
                            "tags": ["Cosplay"],
                        }
                    ]
                },
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://jjcos.com") as client:
        page = await JJCOSSource(Http(client)).by_tag("Hokunaimeko 北乃芽子", 1)
    assert [item.path for item in page.items] == ["/post/eula/"]


PIXIBB_POST = {
    "id": 68068,
    "link": "https://cosplay.pixibb.com/tsuki-16-photos/",
    "date": "2026-11-27T01:07:29",
    "title": {"rendered": "Tsuki_月隐: 圣园未花 (2 photos)"},
    "content": {
        "rendered": (
            '<figure><img src="https://imgx006.pixibb.com/2026/11/26/68068/set-001.jpg"></figure>'
            '<figure><img src="https://imgx006.pixibb.com/2026/11/26/68068/set-002.jpg"></figure>'
        )
    },
    "_embedded": {"wp:term": [[{"name": "Cosplay"}, {"name": "Blue Archive"}]]},
}


@pytest.mark.anyio
async def test_pixibb_listing_and_gallery_come_from_the_cosplay_category() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert "categories=10" in str(request.url)
        return httpx.Response(200, json=[PIXIBB_POST], headers={"x-wp-totalpages": "2"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://cosplay.pixibb.com"
    ) as client:
        source = PixibbSource(Http(client))
        page = await source.latest(1)
        gallery = await source.gallery("/tsuki-16-photos/", limit=20)

    item = page.items[0]
    assert page.has_next_page is True
    assert (item.path, item.title) == ("/tsuki-16-photos/", "Tsuki_月隐: 圣园未花 (2 photos)")
    assert item.image_count == 2
    assert item.tags == ["Cosplay", "Blue Archive"]
    assert item.published_at == "2026-11-27"
    assert item.thumbnail_url == "https://imgx006.pixibb.com/2026/11/26/68068/set-001.jpg"
    assert gallery.image_count == 2
    assert gallery.image_urls[1].endswith("set-002.jpg")
    assert gallery.tags == ["Cosplay", "Blue Archive"]
    assert any("slug=tsuki-16-photos" in url for url in seen)
    # The theme 403s on /wp-json/wp/v2/*; the index.php rest_route form stays open.
    assert all(url.startswith("https://cosplay.pixibb.com/index.php?") for url in seen)
    assert all("rest_route=%2Fwp%2Fv2%2Fposts" in url for url in seen)


@pytest.mark.anyio
async def test_pixibb_rejects_categories_outside_cosplay() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[]))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://cosplay.pixibb.com"
    ) as client:
        source = PixibbSource(Http(client))
        with pytest.raises(SourceError, match="locked to the Cosplay category"):
            await source.popular(1, category="sexy-girls")
    assert PixibbSource.category_names == ("cosplay",)


GALLERYEPIC_CARD = """
<div class="relative flex flex-col gap-3"><a class="space-y-3" href="/en/cosplay/11020"><div class="relative overflow-hidden rounded-md"><img fetchPriority="high" loading="eager" src="https://static.galleryepic.xyz/image/8a504c1c-7b0e-4c94-b0f3-bcaea1146f7c" alt="Jiaorouji Walküre cosplay Übel (Frieren)"/><p class="absolute right-2 bottom-2 text-xs text-white">21<!-- -->P<!-- --> / 3S</p></div><div class="text-md space-y-1"><h3 class="truncate pr-9 leading-none font-medium">Übel</h3><p class="truncate text-xs text-muted-foreground">Frieren</p></div></a><a class="absolute right-0 m-0 py-2 pl-2 bottom-13.5" href="/en/download/cosplay/11020"><svg></svg></a></div>
"""


def test_galleryepic_listing_cards() -> None:
    document = HTMLParser(GALLERYEPIC_CARD)
    items = GalleryEpicSource(None).listing_items(document)  # type: ignore[arg-type]
    assert len(items) == 1
    assert items[0].title == "Übel (Frieren)"
    assert items[0].path == "/en/cosplay/11020"
    assert items[0].image_count == 24
    assert items[0].thumbnail_url == (
        "https://static.galleryepic.xyz/image/8a504c1c-7b0e-4c94-b0f3-bcaea1146f7c"
    )


@pytest.mark.anyio
async def test_galleryepic_listing_flags_the_next_page() -> None:
    html = GALLERYEPIC_CARD + '<a href="/en/cosplays/2">Older galleries → page 2</a>'
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport, base_url="https://galleryepic.com") as client:
        page = await GalleryEpicSource(Http(client)).popular(1)
    assert page.has_next_page is True
    assert [item.path for item in page.items] == ["/en/cosplay/11020"]


def galleryepic_flight_page(cosplay: dict[str, object]) -> str:
    flight = json.dumps({"cosplay": cosplay})
    return (
        "<h1>Jiaorouji Walküre – Übel Cosplay (Frieren)</h1>"
        f"<script>self.__next_f.push([1,{json.dumps(flight)}])</script>"
    )


@pytest.mark.anyio
async def test_galleryepic_gallery_reads_images_from_the_rsc_flight() -> None:
    html = galleryepic_flight_page(
        {
            "id": 11020,
            "photo": 2,
            "selfie": 0,
            "video": None,
            "createdAt": "2026-11-28T10:50:10.704Z",
            "charactersAndCosers": [
                {
                    "coser": {"name": "絞肉姬Walküre", "nameEnglish": "Jiaorouji Walküre"},
                    "character": {
                        "character": "尤贝尔",
                        "characterEnglish": "Übel",
                        "parody": {"parody": "葬送的芙莉莲", "parodyEnglish": "Frieren"},
                    },
                }
            ],
            "images": [
                "f1e128e5-1416-418c-983b-cb729a3e1977",
                "0c978651-9cd0-45e6-804f-4883bac3335e",
            ],
        }
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    async with httpx.AsyncClient(transport=transport, base_url="https://galleryepic.com") as client:
        gallery = await GalleryEpicSource(Http(client)).gallery(
            "/en/cosplay/11020", offset=1, limit=1
        )
    assert gallery.title == "Jiaorouji Walküre – Übel Cosplay (Frieren)"
    assert gallery.image_count == 2
    assert gallery.image_urls == [
        "https://static.galleryepic.xyz/image/0c978651-9cd0-45e6-804f-4883bac3335e"
    ]
    assert gallery.tags == ["Jiaorouji Walküre", "Übel", "Frieren"]
    assert gallery.published_at == "2026-11-28"


EIGHTSE_LISTING = """
<div class="list photo-list"><div class="item photo"><a href="/photo/id-6aa1131e7ea90.html" title="葡萄一番街"><div role="img" class="img" style="background-image:url('https://img.xchina.io/photos/6aa1131e7ea90/00020_600x0.webp');"></div></a><div class="text"><div class="subs"><div><a href="/photos/series-64be21c972ca4.html">国模套图</a></div><div></div></div><div class="title"><a href="/photo/id-6aa1131e7ea90.html">葡萄一番街</a></div><div></div></div><div class="tags"><div>24P + 1V</div><div class="empty"></div><div><i class="far fa-comments"></i>2</div></div></div></div>
<a href="/photos/tag/cosplay/2" class="next"><i class="fa fa-angle-right"></i></a>
"""

EIGHTSE_GALLERY_PAGE1 = """
<script>
    var domain = "https://img.xchina.io";
    var videos = [{"url":"\\/photos\\/6aefd053442dc\\/00001.mp4","filename":"00001.mp4","filesize":"531K"}];
</script>
<div class="info-card photo-detail"><div class="item"><div class="icon"></div><div class="text">緋英水着</div></div><div class="item"><div class="icon"></div><div class="text">3P</div></div><div class="item floating"><div class="model-avatar-container"><a href="/photos/model-69ac9ff891d18.html"><div class="model-item"><div>Machi马吉</div></div></a></div></div><div class="item tags-line"><div class="icon"></div><div class="text"><div class="tag">EXIF</div><a href="/photos/tag/stockings"><div class="tag">丝袜</div></a></div></div></div>
<div class="pager"><a href="/photo/id-6aefd053442dc/1.html" class="pager-num current">1</a><a href="/photo/id-6aefd053442dc/2.html" class="next"><i class="fa fa-angle-right"></i></a></div>
<div class="list photo-items"><div class="item photo-image"><a href="/photoShow.html?id=one"><div role="img" class="img" style="background-image:url('https://img.xchina.io/photos/6aefd053442dc/00001_600x0.webp');"></div></a><div class="tags"><div>No. 1</div></div></div><div class="item photo-image"><a href="/photoShow.html?id=two"><div role="img" class="img" style="background-image:url('https://img.xchina.io/photos/6aefd053442dc/00002_600x0.webp');"></div></a><div class="tags"><div>No. 2</div></div></div></div>
"""

EIGHTSE_GALLERY_PAGE2 = """
<div class="list photo-items"><div class="item photo-image"><a href="/photoShow.html?id=three"><div role="img" class="img" style="background-image:url('https://img.xchina.io/photos/6aefd053442dc/00003_600x0.webp');"></div></a><div class="tags"><div>No. 3</div></div></div></div>
<div class="pager"><a href="/photo/id-6aefd053442dc/1.html" class="pager-num">1</a><a href="/photo/id-6aefd053442dc/2.html" class="pager-num current">2</a></div>
"""


def test_eightse_listing_cards() -> None:
    document = HTMLParser(EIGHTSE_LISTING)
    items = EightSeSource(None).listing_items(document)  # type: ignore[arg-type]
    assert len(items) == 1
    assert items[0].title == "葡萄一番街"
    assert items[0].path == "/photo/id-6aa1131e7ea90.html"
    assert items[0].image_count == 24
    assert items[0].has_video is True
    assert items[0].thumbnail_url == ("https://img.xchina.io/photos/6aa1131e7ea90/00020_600x0.webp")


def eightse_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/2.html"):
            return httpx.Response(200, text=EIGHTSE_GALLERY_PAGE2)
        return httpx.Response(200, text=EIGHTSE_GALLERY_PAGE1)

    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_eightse_gallery_follows_pages_and_rewrites_full_size_images() -> None:
    async with httpx.AsyncClient(
        transport=eightse_transport(), base_url="https://8se.me"
    ) as client:
        gallery = await EightSeSource(Http(client)).gallery("/photo/id-6aefd053442dc.html")
    assert gallery.title == "緋英水着"
    assert gallery.image_count == 3
    assert gallery.image_urls == [
        "https://img.xchina.io/photos/6aefd053442dc/00001.jpg",
        "https://img.xchina.io/photos/6aefd053442dc/00002.jpg",
        "https://img.xchina.io/photos/6aefd053442dc/00003.jpg",
    ]
    assert gallery.tags == ["Machi马吉", "丝袜"]
    assert gallery.has_more_images is False
    assert gallery.image_assets[0].headers == {"Accept": "image/avif,image/webp,*/*"}
    assert gallery.has_video is True
    assert [(asset.kind, asset.url) for asset in gallery.video_assets] == [
        ("mp4", "https://img.xchina.io/photos/6aefd053442dc/00001.mp4")
    ]
    assert gallery.video_assets[0].headers == {
        "Referer": "https://8se.me/photo/id-6aefd053442dc.html"
    }


@pytest.mark.anyio
async def test_eightse_gallery_reports_the_known_total_when_the_window_stops_early() -> None:
    async with httpx.AsyncClient(
        transport=eightse_transport(), base_url="https://8se.me"
    ) as client:
        gallery = await EightSeSource(Http(client)).gallery("/photo/id-6aefd053442dc.html", limit=1)
    assert gallery.image_urls == ["https://img.xchina.io/photos/6aefd053442dc/00001.jpg"]
    assert gallery.image_count == 3
    assert gallery.has_more_images is True


NSHENS_PHOTO_ROW = {
    "postId": "58058",
    "title": "[寫真-Cosplay] 二佐Nisa40P",
    "slug": "free10090170%E4%BA%8C%E4%BD%90nisa",
    "img": "https://s.lovestatic.com/img/origin/free/10090170/a.webp",
    "date": "2026-12-07 00:00:00",
    "isVideo": 0,
    "y": "2026",
    "m": "12",
    "d": "07",
}
NSHENS_VIDEO_ROW = {
    "postId": "17568",
    "title": "[Model Media]Like Cosplay's shared roommate",
    "slug": "model-mediavideo1796574721",
    "img": "https://o.chvideo.online/img/origin/model media/10093556/a_thumb.jpg",
    "date": "2026-12-07 02:07:02",
    "isVideo": 1,
    "y": "2026",
    "m": "12",
    "d": "07",
}


def nshens_payload(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/getPostList"):
        data = {"list": [NSHENS_PHOTO_ROW], "total": 679}
    elif path.endswith("/getCvPostList"):
        data = {"list": [NSHENS_VIDEO_ROW], "total": 47}
    elif path.endswith("/getPost"):
        data = {
            "title": "[寫真-Cosplay] 二佐Nisa40P",
            "date": "2026-12-07 00:00:00",
            "total": 2,
            "needVip": 0,
            "photoList": [
                {"photourl": "https://s.lovestatic.com/img/origin/free/10090170/1.webp"},
                {"photourl": "https://s.lovestatic.com/img/origin/free/10090170/2.webp"},
            ],
            "tagList": [{"name": "Cosplay"}, {"name": "二佐Nisa"}],
        }
    elif path.endswith("/getCvPost"):
        vip = request.url.params.get("id") == "17568"
        data = {
            "title": "[Model Media]Like Cosplay's shared roommate",
            "date": "2026-12-07 02:07:02",
            "total": 0,
            "needVip": 1 if vip else 0,
            "photoList": [],
            "videoList": [
                {
                    "videourl": "" if vip else "https://o.chvideo.online/video/origin/a.mp4",
                    "poster": "https://o.chvideo.online/img/origin/model media/10093556/a.jpg",
                }
            ],
            "tagList": [{"name": "Model Media"}],
        }
    else:
        return httpx.Response(404, text="not found")
    return httpx.Response(200, json={"errno": 0, "data": data})


@pytest.mark.anyio
async def test_nshens_photo_listing_and_gallery_come_from_the_embed_api() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.url.path}?{request.url.query.decode()}")
        return nshens_payload(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = NshensSource(Http(client))
        page = await source.popular(1)
        gallery = await source.gallery("/post/58058/free10090170%E4%BA%8C%E4%BD%90nisa", limit=2)

    item = page.items[0]
    assert page.has_next_page is True
    assert item.path == "/post/58058/free10090170%E4%BA%8C%E4%BD%90nisa"
    assert item.url == ("https://nshens.com/web/2026/12/07/free10090170%E4%BA%8C%E4%BD%90nisa")
    assert item.thumbnail_url == "https://s.lovestatic.com/img/origin/free/10090170/a.webp"
    assert (item.published_at, item.has_video) == ("2026-12-07", False)
    assert gallery.image_count == 2
    assert gallery.image_urls[1].endswith("/2.webp")
    assert gallery.tags == ["Cosplay", "二佐Nisa"]
    assert gallery.video_assets == []
    assert any("n=100" in url for url in seen)


@pytest.mark.anyio
async def test_nshens_video_category_paths_resolve_through_get_cv_post() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return nshens_payload(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = NshensSource(Http(client))
        listing = await source.popular(1, category="video")
        playable = await source.gallery("/video/14782", limit=4)
        vip = await source.gallery("/video/17568", limit=4)

    assert [item.path for item in listing.items] == ["/video/17568"]
    assert listing.items[0].has_video is True
    assert [asset.kind for asset in playable.video_assets] == ["mp4"]
    assert playable.video_assets[0].url.startswith("https://o.chvideo.online/video/")
    assert playable.video_assets[0].poster.endswith(".jpg")
    assert playable.has_video is True
    assert vip.has_video is True
    assert vip.video_assets == []


@pytest.mark.anyio
async def test_nshens_latest_videos_stay_in_the_photo_id_space() -> None:
    row = dict(NSHENS_PHOTO_ROW, postId="58063", isVideo=1, slug="free-video", title="PANS 1482")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/latestPost"):
            return httpx.Response(200, json={"errno": 0, "data": {"list": [row], "total": 1}})
        if request.url.path.endswith("/getPost"):
            return httpx.Response(
                200,
                json={
                    "errno": 0,
                    "data": {
                        "title": "PANS 1482",
                        "total": 0,
                        "photoList": [],
                        "videoList": [
                            {
                                "videourl": "https://s.lovestatic.com/video/origin/a.mp4",
                                "poster": "",
                            }
                        ],
                    },
                },
            )
        return httpx.Response(404, text="not found")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = NshensSource(Http(client))
        page = await source.latest(1)
        gallery = await source.gallery(page.items[0].path, limit=4)

    assert page.items[0].path.startswith("/post/58063/")
    assert [asset.kind for asset in gallery.video_assets] == ["mp4"]
    assert gallery.video_assets[0].poster is None
    assert gallery.has_video is True


CHOTTIE_PHOTO_ROW = {
    "postId": "55221",
    "title": "桃良阿宅 - 链锯人 蕾塞",
    "img": "https://s.adclickto.com/img/origin/寫真-cosplay/10091819/snapshot_1.webp",
    "date": "2026-12-08 00:00:00",
    "isVideo": 0,
}
CHOTTIE_VIDEO_ROW = {
    "postId": "17570",
    "title": "[JDHOT Media]Friends, Season 1",
    "img": "https://o.chvideo.online/img/origin/jdhot media/10093556/a_thumb.jpg",
    "date": "2026-12-07 02:07:02",
    "isVideo": 1,
}


def chottie_payload(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/getpostlist"):
        data = {"postList": [CHOTTIE_PHOTO_ROW], "total": 721}
    elif path.endswith("/getcvpostlist"):
        data = {"postList": [CHOTTIE_VIDEO_ROW], "total": 47}
    elif path.endswith("/latestPost"):
        data = {"postList": [dict(CHOTTIE_VIDEO_ROW, postId="55235", title="VIP Online Video")]}
    elif path.endswith("/getpost"):
        data = {
            "title": "桃良阿宅 - 链锯人 蕾塞",
            "date": "2026-12-08 00:00:00",
            "total": 2,
            "needVip": 1,
            "normal": {
                "imgList": [
                    "https://s.adclickto.com/img/origin/寫真-cosplay/10091819/1.webp",
                    "https://s.adclickto.com/img/origin/寫真-cosplay/10091819/2.webp",
                ]
            },
            "tagList": [{"name": "Cosplay"}],
        }
    elif path.endswith("/getcvpost"):
        data = {
            "title": "[JDHOT Media]Friends, Season 1",
            "date": "2026-12-07 02:07:02",
            "needVip": 0,
            "videoList": [
                {
                    "link": "https://o.chvideo.online/video/origin/jdhot media/a.mp4",
                    "poster": "https://o.chvideo.online/img/origin/jdhot media/a.jpg",
                }
            ],
            "tagList": [{"name": "Video"}],
        }
    else:
        return httpx.Response(404, text="not found")
    return httpx.Response(200, json={"errno": 0, "data": data})


@pytest.mark.anyio
async def test_chinesehottie_photo_listing_and_gallery_paginate_through_getpost() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return chottie_payload(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ChineseHottieSource(Http(client))
        page = await source.popular(1)
        gallery = await source.gallery("/blog/archives/55221", limit=2)

    item = page.items[0]
    assert page.has_next_page is True
    assert (item.path, item.has_video) == ("/blog/archives/55221", False)
    assert item.url == "https://www.chinesehottie.com/blog/archives/55221"
    assert gallery.image_count == 2
    assert gallery.image_urls[1].endswith("/2.webp")
    assert gallery.tags == ["Cosplay"]
    assert gallery.url == "https://www.chinesehottie.com/blog/archives/55221"


@pytest.mark.anyio
async def test_chinesehottie_video_category_uses_getcvpost() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return chottie_payload(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ChineseHottieSource(Http(client))
        listing = await source.popular(1, category="video")
        gallery = await source.gallery("/video/17570", limit=4)

    assert [item.path for item in listing.items] == ["/video/17570"]
    assert listing.items[0].has_video is True
    assert gallery.url == "https://www.chinesehottie.com/blog/archives/17570?type=cv"
    assert gallery.image_urls == []
    assert [asset.kind for asset in gallery.video_assets] == ["mp4"]
    assert gallery.video_assets[0].url.startswith("https://o.chvideo.online/video/")
    assert gallery.has_video is True


@pytest.mark.anyio
async def test_chinesehottie_latest_video_keeps_the_photo_space_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/latestPost"):
            return httpx.Response(
                200,
                json={
                    "errno": 0,
                    "data": {"postList": [dict(CHOTTIE_VIDEO_ROW, postId="55235")], "total": 1},
                },
            )
        return chottie_payload(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ChineseHottieSource(Http(client))
        page = await source.latest(1)

    assert [item.path for item in page.items] == ["/blog/archives/55235"]
    assert page.items[0].has_video is True


COSPLAY3X_POST = {
    "link": "https://cosplay3x.com/umeko-j-cosplay-sex-malfoy/",
    "date": "2026-11-15T09:48:07",
    "title": {"rendered": "Umeko J Cosplay Sex Malfoy"},
    "content": {
        "rendered": (
            '<figure><img src="https://blogger.googleusercontent.com/img/a/preview.jpg"></figure>'
            '<video><source type="video/mp4" src="https://cosplay3x.com/wp-content/uploads/'
            '2026/12/clip.mp4?_=1"></video>'
        )
    },
}
COSPLAY3X_PAGE = """
<article class="penci-single-artcontent">
  <h1 class="entry-title penci-entry-title">Umeko J Cosplay Sex Malfoy</h1>
  <time class="entry-date published updated" datetime="2026-11-15T09:48:07+00:00">Nov 15</time>
  <div class="entry-content">
    <img src="https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEhcUdy6OT9l">
    <img src="https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEjJjykq-2HBruknLY2Tjew">
    <video class="wp-video-shortcode">
      <source type="video/mp4" src="https://cosplay3x.com/wp-content/uploads/2026/12/clip.mp4?_=1">
    </video>
  </div>
  <a rel="tag" href="https://cosplay3x.com/tag/umeko-j/">Umeko J</a>
</article>
"""


@pytest.mark.anyio
async def test_cosplay3x_listing_uses_wp_rest_and_gallery_reads_the_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/wp-json/wp/v2/posts"):
            return httpx.Response(200, json=[COSPLAY3X_POST], headers={"x-wp-totalpages": "3"})
        return httpx.Response(200, text=COSPLAY3X_PAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = Cosplay3XSource(Http(client))
        page = await source.latest(1)
        gallery = await source.gallery("/umeko-j-cosplay-sex-malfoy/")

    item = page.items[0]
    assert page.has_next_page is True
    assert item.path == "/umeko-j-cosplay-sex-malfoy/"
    assert item.has_video is True
    assert gallery.image_urls == [
        "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEhcUdy6OT9l",
        "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEjJjykq-2HBruknLY2Tjew",
    ]
    assert gallery.tags == ["Umeko J"]
    assert gallery.published_at == "2026-11-15"
    assert [asset.kind for asset in gallery.video_assets] == ["mp4"]
    assert gallery.video_assets[0].url.endswith("/2026/12/clip.mp4?_=1")
    assert gallery.video_assets[0].headers == {
        "Referer": "https://cosplay3x.com/umeko-j-cosplay-sex-malfoy/"
    }


@pytest.mark.anyio
async def test_cosplay3x_gallery_keeps_the_slug_encoded_in_the_video_referer() -> None:
    """A decoded Chinese slug would put non-ASCII bytes in the Referer header."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text=COSPLAY3X_PAGE)

    encoded = "/%E7%B4%AB%E5%95%8A%E7%B4%AB-yaoyao8417-cosplay-sex-wang-zhaojun/"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = Cosplay3XSource(Http(client))
        gallery = await source.gallery(encoded)

    referer = gallery.video_assets[0].headers["Referer"]
    assert referer == f"https://cosplay3x.com{encoded}"
    assert referer.isascii()
    assert requested == [f"https://cosplay3x.com{encoded}"]


def test_new_sources_are_registered_with_their_image_hosts() -> None:
    registry = SourceRegistry(http=None)  # type: ignore[arg-type]
    assert registry.by_url("https://nshens.com/web/2026/12/07/some-slug").id == "nshens"
    assert registry.by_url("https://www.chinesehottie.com/blog/archives/55216").id == (
        "chinesehottie"
    )
    assert registry.by_url("https://cosplay3x.com/umeko-j/").id == "cosplay3x"
    hosts = source_allowed_hosts()
    for host in (
        "https://s.lovestatic.com",
        "https://o.chvideo.online",
        "https://s.adclickto.com",
        "https://blogger.googleusercontent.com",
    ):
        assert host in hosts


BUONDUA_PAGE_ONE = (
    """
<html><body>
<article class="article">
  <h1 class="article-header">Coser@钛合金TiTi: 雪地靴</h1>
  <div class="article-info">🕒 02:13 14-04-2026</div>
  <div class="article-fulltext">
"""
    + "".join(f'    <img src="https://buondua.com/i/{index}.webp">\n' for index in range(20))
    + """
  </div>
  <nav class="pagination">
    <a href="/coser-a-1">1</a>
    <a href="/coser-a-1?page=1">1</a>
    <a href="/coser-a-1?page=2">2</a>
  </nav>
</article>
<div class="article-tags">
  <a class="tag"><span>#Cosplay</span></a>
  <a class="tag"><span>#钛合金TiTi</span></a>
</div>
</body></html>
"""
)
BUONDUA_PAGE_TWO = """
<html><body>
<article class="article">
  <h1 class="article-header">Coser@钛合金TiTi: 雪地靴</h1>
  <div class="article-info">🕒 02:13 14-04-2026</div>
  <div class="article-fulltext">
    <img src="https://buondua.com/i/20.webp">
    <img src="https://buondua.com/i/21.webp">
    <img src="https://buondua.com/i/22.webp">
    <img src="https://buondua.com/i/23.webp">
  </div>
  <div class="article-tags">
    <a class="tag"><span>#Cosplay</span></a>
    <a class="tag"><span>#钛合金TiTi</span></a>
  </div>
  <nav class="pagination">
    <a href="/coser-a-1">1</a>
    <a href="/coser-a-1?page=2">2</a>
  </nav>
</article>
</body></html>
"""


@pytest.mark.anyio
async def test_buondua_gallery_dedupes_tags_and_does_not_claim_video_from_the_title() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, text=BUONDUA_PAGE_TWO)
        return httpx.Response(200, text=BUONDUA_PAGE_ONE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BuonDuaSource(Http(client))
        page = await source.gallery("/coser-a-1")

    assert page.title == "Coser@钛合金TiTi: 雪地靴"
    assert page.tags == ["Cosplay", "钛合金TiTi"]
    assert page.published_at == "2026-04-14"
    assert page.has_video is False
    assert len(page.image_urls) == 24
    assert page.image_count == 24
    assert page.has_more_images is False


@pytest.mark.anyio
async def test_buondua_gallery_reports_more_images_when_the_window_stops_early() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, text=BUONDUA_PAGE_TWO)
        return httpx.Response(200, text=BUONDUA_PAGE_ONE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BuonDuaSource(Http(client))
        page = await source.gallery("/coser-a-1", limit=20)

    assert len(page.image_urls) == 20
    assert page.image_count is None
    assert page.has_more_images is True


COSBLAY_POST = {
    "link": "https://cosblay.com/178824.html",
    "date": "2026-12-07T21:00:00",
    "title": {"rendered": "Coser@燜燜碳: 死庫水"},
    "content": {
        "rendered": (
            '<figure><img src="https://c1.cosblay.com/wp-content/uploads/2026/12/'
            '08/168971080158251.webp"></figure>'
        )
    },
}
COSBLAY_PAGE = """
<article class="post">
  <h1 class="entry-title">Coser@燜燜碳: 死庫水</h1>
  <time class="entry-date published" datetime="2026-12-07T21:00:00+08:00">12月 7</time>
  <div class="entry-content">
    <img src="https://c1.cosblay.com/wp-content/uploads/2026/12/08/168971080158251.webp">
    <img src="https://c1.cosblay.com/wp-content/uploads/2026/12/08/1689710801582520.webp">
  </div>
  <span class="tags-links">
    <a rel="tag" href="https://cosblay.com/tag/cosplay/">Cosplay</a>
    <a rel="tag" href="https://cosblay.com/tag/%e7%87%9c%e7%87%9c%e7%a2%b3/">焖焖碳-</a>
  </span>
</article>
"""


@pytest.mark.anyio
async def test_cosblay_listing_pins_the_cosplay_category_and_gallery_reads_the_page() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/wp-json/wp/v2/categories":
            return httpx.Response(200, json=[{"id": 13, "slug": "cosplay"}])
        if request.url.path == "/wp-json/wp/v2/posts":
            seen.append(request.url.params.get("categories"))
            return httpx.Response(200, json=[COSBLAY_POST], headers={"x-wp-totalpages": "3025"})
        return httpx.Response(200, text=COSBLAY_PAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = CosblaySource(Http(client))
        page = await source.popular(1)
        gallery = await source.gallery("/178824.html")

    assert seen == ["13"]
    item = page.items[0]
    assert page.has_next_page is True
    assert item.path == "/178824.html"
    assert item.title == "Coser@燜燜碳: 死庫水"
    assert item.published_at == "2026-12-07"
    assert item.image_count == 1
    assert gallery.image_urls == [
        "https://c1.cosblay.com/wp-content/uploads/2026/12/08/168971080158251.webp",
        "https://c1.cosblay.com/wp-content/uploads/2026/12/08/1689710801582520.webp",
    ]
    assert gallery.tags == ["Cosplay", "焖焖碳-"]
    assert gallery.published_at == "2026-12-07"
    assert gallery.has_video is False


@pytest.mark.anyio
async def test_cosblay_rejects_categories_outside_cosplay() -> None:
    source = CosblaySource(http=None)  # type: ignore[arg-type]
    with pytest.raises(SourceError, match="cosplay category only"):
        await source.popular(1, "gravure")


WNACG_LISTING_PAGE = """
<html><body>
<ul class="cc">
  <li class="gallary_item">
    <div class="pic_box">
      <a href="/photos-index-aid-410972.html">
        <img src="//t4.qy0.ru/data/t/4109/72/17966484825205188.webp">
      </a>
    </div>
    <div class="info">
      <div class="title"><a href="/photos-index-aid-410972.html">月亮hoshi - 碧蓝航线 莫加多尔</a></div>
      <div class="info_col">14張圖片，創建於2026-12-07 21:01:22</div>
    </div>
  </li>
  <li class="gallary_item">
    <div class="pic_box">
      <a href="/photos-index-aid-410971.html">
        <img src="//t4.qy0.ru/data/t/4109/71/17966484705986937.webp">
      </a>
    </div>
    <div class="info">
      <div class="title"><a href="/photos-index-aid-410971.html">贝贝琪Becky - 尼古喵喵</a></div>
      <div class="info_col">75張圖片，創建於2026-12-06 10:00:00</div>
    </div>
  </li>
</ul>
<div class="bot_toolbar cc">
  <div class="f_left paginator">
    <span class="thispage">1</span>
    <a href="/albums-index-page-2-cate-3.html">2</a>
    <span class="next"><a href="/albums-index-page-2-cate-3.html">後頁&gt;</a></span>
  </div>
</div>
</body></html>
"""
WNACG_ALBUM_PAGE = """
<html><body><div id="bodywrap">
  <h2>月亮hoshi - 碧蓝航线 莫加多尔</h2>
  <div class="asTBcell">
    <div class="addtags">
      標籤：<a class="tagshow" href="/albums-index-tag-a.html">長劉海</a>
      <a class="tagshow" href="/albums-index-tag-b.html">高跟鞋</a>
    </div>
    <div class="info_col">上傳於2026-12-07</div>
  </div>
</div></body></html>
"""
WNACG_ITEM_PAGE = """
<script>
mReader.initData({"page_url":["http://img5.qy0.ru/data/4109/72/0001.webp?verify=1-abc",
"http://img5.qy0.ru/data/4109/72/0002.webp?verify=1-def"],"total":2});
</script>
"""


@pytest.mark.anyio
async def test_wnacg_listing_and_gallery_read_the_cosplay_album_category() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(f"{request.url.path}?{request.url.query}")
        if request.url.path == "/albums-index-cate-3.html":
            return httpx.Response(200, text=WNACG_LISTING_PAGE)
        if request.url.path == "/photos-item-aid-410972.html":
            return httpx.Response(200, text=WNACG_ITEM_PAGE)
        return httpx.Response(200, text=WNACG_ALBUM_PAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = WnacgSource(Http(client))
        page = await source.popular(1)
        gallery = await source.gallery("/photos-index-aid-410972.html")

    assert page.has_next_page is True
    first, second = page.items
    assert first.path == "/photos-index-aid-410972.html"
    assert first.title == "月亮hoshi - 碧蓝航线 莫加多尔"
    assert first.image_count == 14
    assert first.published_at == "2026-12-07"
    assert first.thumbnail_url == "https://t4.qy0.ru/data/t/4109/72/17966484825205188.webp"
    assert second.image_count == 75
    assert gallery.title == "月亮hoshi - 碧蓝航线 莫加多尔"
    assert gallery.image_urls == [
        "https://img5.qy0.ru/data/4109/72/0001.webp?verify=1-abc",
        "https://img5.qy0.ru/data/4109/72/0002.webp?verify=1-def",
    ]
    assert gallery.tags == ["長劉海", "高跟鞋"]
    assert gallery.published_at == "2026-12-07"
    assert requested[0].startswith("/albums-index-cate-3.html?")


@pytest.mark.anyio
async def test_wnacg_rejects_categories_outside_cosplay() -> None:
    source = WnacgSource(http=None)  # type: ignore[arg-type]
    with pytest.raises(SourceError, match="cosplay category only"):
        await source.latest(1, "manga")

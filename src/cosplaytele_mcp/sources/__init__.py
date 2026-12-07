from __future__ import annotations

from typing import TYPE_CHECKING

from cosplaytele_mcp.htmlutil import host_key
from cosplaytele_mcp.sources.baobua import BaoBuaSource
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.sources.beauty3600000 import Beauty3600000Source
from cosplaytele_mcp.sources.buondua import BuonDuaSource
from cosplaytele_mcp.sources.chinesehottie import ChineseHottieSource
from cosplaytele_mcp.sources.cosblay import CosblaySource
from cosplaytele_mcp.sources.cosplay3x import Cosplay3XSource
from cosplaytele_mcp.sources.cosplaytele import CosplayTeleSource
from cosplaytele_mcp.sources.coswives import CosWivesSource
from cosplaytele_mcp.sources.cup2d import Cup2DSource
from cosplaytele_mcp.sources.eightse import EightSeSource
from cosplaytele_mcp.sources.everia import EveriaSource
from cosplaytele_mcp.sources.foamgirl import FoamGirlSource
from cosplaytele_mcp.sources.fourkhd import FourKHDSource
from cosplaytele_mcp.sources.galleryepic import GalleryEpicSource
from cosplaytele_mcp.sources.hentaicosplay import HentaiCosplaySource
from cosplaytele_mcp.sources.jjcos import JJCOSSource
from cosplaytele_mcp.sources.kiutaku import KiutakuSource
from cosplaytele_mcp.sources.lovecutes import LoveCutesSource
from cosplaytele_mcp.sources.misskon import MissKonSource
from cosplaytele_mcp.sources.mitaku import MitakuSource
from cosplaytele_mcp.sources.nshens import NshensSource
from cosplaytele_mcp.sources.ososedki import OsosedkiSource
from cosplaytele_mcp.sources.pixibb import PixibbSource
from cosplaytele_mcp.sources.simplycosplay import SimplyCosplaySource
from cosplaytele_mcp.sources.wnacg import WnacgSource
from cosplaytele_mcp.sources.xasiat import XasiatSource

if TYPE_CHECKING:
    from cosplaytele_mcp.http import Http
    from cosplaytele_mcp.models import SourceId

SOURCE_TYPES = (
    CosplayTeleSource,
    HentaiCosplaySource,
    EveriaSource,
    MissKonSource,
    FourKHDSource,
    KiutakuSource,
    Cup2DSource,
    Beauty3600000Source,
    FoamGirlSource,
    OsosedkiSource,
    MitakuSource,
    LoveCutesSource,
    SimplyCosplaySource,
    JJCOSSource,
    BuonDuaSource,
    XasiatSource,
    BaoBuaSource,
    CosWivesSource,
    PixibbSource,
    EightSeSource,
    GalleryEpicSource,
    NshensSource,
    ChineseHottieSource,
    Cosplay3XSource,
    CosblaySource,
    WnacgSource,
)

HOST_TO_SOURCE = {host_key(cls.base_url): cls.id for cls in SOURCE_TYPES}


def source_allowed_hosts() -> tuple[str, ...]:
    hosts: list[str] = []
    seen: set[str] = set()
    for cls in SOURCE_TYPES:
        for raw in (cls.base_url, *cls.extra_hosts):
            key = host_key(raw)
            if not key or key in seen:
                continue
            seen.add(key)
            hosts.append(raw)
    return tuple(hosts)


class SourceRegistry:
    def __init__(self, http: Http) -> None:
        self._sources = {cls.id: cls(http) for cls in SOURCE_TYPES}

    def get(self, source_id: SourceId) -> GallerySource:
        try:
            return self._sources[source_id]
        except KeyError as exc:
            raise SourceError(f"Unknown source {source_id!r}") from exc

    def all(self) -> list[GallerySource]:
        return list(self._sources.values())

    def by_url(self, url: str) -> GallerySource:
        host = host_key(url)
        if not host:
            raise SourceError(f"Not a gallery URL: {url}")
        source_id = HOST_TO_SOURCE.get(host)
        if source_id is None:
            for cls in SOURCE_TYPES:
                base = host_key(cls.base_url)
                if host == base or (base and host.endswith(f".{base}")):
                    source_id = cls.id
                    break
        if source_id is None:
            known = ", ".join(sorted({host_key(cls.base_url) for cls in SOURCE_TYPES}))
            raise SourceError(f"No source for host {host!r}. Known hosts: {known}")
        return self.get(source_id)


__all__ = ["GallerySource", "SourceError", "SourceRegistry", "source_allowed_hosts"]

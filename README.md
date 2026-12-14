# CosplayTele MCP

面向 CosplayTele 及同类图库站点的 MCP 2（Model Context Protocol，规范 2026-07-28）服务器。

需要 Python 3.14+。已发布：[cosplaytele-mcp](https://pypi.org/project/cosplaytele-mcp/)。

## 安装

```bash
uvx cosplaytele-mcp
```

`uvx` 会临时拉取包并走 stdio 启动，适合直接接到宿主。持久安装：

```bash
uv tool install cosplaytele-mcp
# 或
pip install cosplaytele-mcp
```

装完后命令是 `cosplaytele-mcp`。

视频下载依赖 `cryptography`（已在依赖中）；`download_video` 用 `ffmpeg` 把 HLS 分片转封装成 MP4，系统需安装 `ffmpeg`（`brew install ffmpeg`），未安装时保留 `.ts`。

## 接入宿主

推荐用 `uvx`，不必克隆仓库。若宿主找不到 `uvx`，把 `command` 换成 `uvx` 的绝对路径（常见是 `~/.local/bin/uvx`）。

Claude Desktop / Cursor（`mcpServers`）：

```json
{
  "mcpServers": {
    "cosplaytele": {
      "command": "uvx",
      "args": ["cosplaytele-mcp"]
    }
  }
}
```

已用 `uv tool install` 或 `pip install` 时：

```json
{
  "mcpServers": {
    "cosplaytele": {
      "command": "cosplaytele-mcp"
    }
  }
}
```

VS Code `.vscode/mcp.json`：

```json
{
  "servers": {
    "cosplaytele": {
      "type": "stdio",
      "command": "uvx",
      "args": ["cosplaytele-mcp"]
    }
  }
}
```

## 运行

stdio（给宿主用）：

```bash
uvx cosplaytele-mcp
# 或已安装后
cosplaytele-mcp
```

HTTP：

```bash
uvx cosplaytele-mcp --transport streamable-http --port 8000
# 或
cosplaytele-mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

对外绑定时必须显式列出可信的浏览器 Origin：

```bash
cosplaytele-mcp --transport streamable-http --host 0.0.0.0 --port 8000 \
  --allowed-host mcp.example.com \
  --allowed-origin https://mcp.example.com
```

`--host` 只是本地监听地址；`--allowed-host` 必须填写反向代理转发的 Host（可重复指定，
也可使用 `example.com:*` 匹配端口）。非 localhost 监听时，`--allowed-host` 和
`--allowed-origin` 都是必填项。生产环境还应在反向代理或网关启用 HTTPS、认证、限流和审计。
本项目只公开现代 Streamable HTTP；旧版 HTTP+SSE 已从 CLI 移除。

`popular_kind=archive` 表示源站的分类或默认归档，不表示按统计热度排名。`ranking_kinds`
与内容 `categories` 分开列出。

## 网页界面（可选）

MCP 是给宿主用的。界面是独立的 **Nuxt 进程**：Python 只暴露 JSON API、图片代理和下载任务，
Nuxt 负责 SSR、PWA 和灯箱，直接看解析后的干净结果，跳过源站广告、弹窗和跳转。两边共用同一套
源适配器（`service.py`），所以某个源改版时只需修一处。

### 后端（Python）

`--web` 需要可选的 `web` extra（Pillow，用于图片缩放）：

```bash
uv tool install "cosplaytele-mcp[web]"
# 或者从仓库安装
uv sync --extra web
```

API key 可以写在 `.env`（默认读取当前目录的 `.env`），也可以给参数或环境变量：

```dotenv
COSPLAYTELE_API_KEY=change-me
# 可选：设置后 GET / 会 302 到这里
COSPLAYTELE_WEB_URL=http://127.0.0.1:3000/
```

```bash
cosplaytele-mcp --transport streamable-http --port 8000 --web
# 等价于
COSPLAYTELE_API_KEY=... cosplaytele-mcp --transport streamable-http --port 8000 --web
```

`--web` 只能配 `streamable-http`；stdio 模式没有 HTTP 服务，传了会直接报错。真实环境变量优先于
`.env`，`.env` 优先于默认值。

参数：

| 参数 | 说明 |
| --- | --- |
| `--web` | 挂载 `/api/*`。与 MCP 共用 `/mcp` 之外的路径 |
| `--api-key` | 必需。也可用环境变量 `COSPLAYTELE_API_KEY` 或 `.env` |
| `--env-file` | 读取 `COSPLAYTELE_*` 的文件，默认 `.env`；文件不存在会被忽略 |
| `--data-dir` | 数据库、图片缓存、下载目录。默认 `$XDG_DATA_HOME/cosplaytele-mcp`，否则 `~/.local/share/cosplaytele-mcp` |
| `--cache-mb` | 图片代理缓存上限，默认 2048 |
| `--web-frontend-url` | 设置后 `GET /` 302 到 Nuxt；默认取 `COSPLAYTELE_WEB_URL` |
| `--web-secure-cookie` | 经 HTTPS 反向代理时打开，给会话 cookie 加 `Secure` |

### 前端（Nuxt）

需要 Node ≥ 22 和 pnpm：

```bash
cd frontend
pnpm install
NUXT_API_BASE=http://127.0.0.1:8000 pnpm dev     # 开发：http://127.0.0.1:3000
pnpm build && node .output/server/index.mjs      # 生产：默认也是 3000
```

`NUXT_API_BASE` 是 Nitro 服务端访问 Python API 的地址（默认 `http://127.0.0.1:8000`）。
浏览器只访问 Nuxt 的 `/api/*`，由 `server/routes/api/[...path].ts` 原样转发（含 cookie），
所以前端和后端可以分开部署。

功能：

- **搜索 / 排行 / 标签 / 相近**：全部源，结果按源交错，单个源失败只影响自己的条目（工具栏显示失败数）
- **图集浏览**：SSR 首屏，灯箱由 lightGallery 提供，支持缩放、缩略图、全屏和自动播放
- **收藏与历史**：SQLite 持久化，收藏可从任意卡片一键切换，历史一键清空
- **视频播放**：图集里的 MP4 / HLS 直接在页面内播放，HLS 由 hls.js 驱动（Safari 用原生），
  分片经 `/api/video/*` 代理，源站的短时效 token 和 IP 绑定都不出浏览器
- **下载**：整套图集或视频落到 `--data-dir`，后台任务带进度，可取消
- **导出 Markdown**：生成带图片链接的 `.md`，链接指向代理，浏览器里直接能渲染
- **随机**：随便挑一个源的热门页取一张
- **PWA**：`manifest.webmanifest` + service worker，可加到手机主屏；只预缓存带哈希的静态资源，
  `/api/*` 始终走网络，数据不会过期

### 图片代理

`/api/img?u=<源图 URL>&h=<请求头包>&w=<32..4096>&q=<1..100>&f=webp|jpeg|png`。
`w` / `q` / `f` 可选，由 `@nuxt/image` 的自定义 provider 自动附加；不传就回原图。
无效参数回 400，超出源站 allowlist 回 403，超过单图上限回 413。压缩后的结果按
`变体 + 内容哈希` 缓存，LRU 淘汰，所以同一张图的不同宽度互不影响。

### 视频代理

- `/api/video?u=<MP4 URL>&h=<请求头包>`：转发 `Range`，播放器可以随意拖动。
- `/api/video/playlist?u=<m3u8 URL 或 cossora embed URL>&embed=1&h=`：服务端解析播放器页
  或主播放列表，只回媒体播放列表，并把每条分片改写成
  `/api/video/segment?u=<分片 URL>&h=`，这样短时效 token 和 IP 绑定都留在服务端。
- `/api/video/segment?u=<分片 URL>&h=`：分片代理，同样转发 `Range`。

三个端点都走视频专用的 `Http`，allowlist 为 `cossora.stream`、`chvideo.online`、
`adclickto.com`、`cosplay3x.com`、`cosblay.com`、`xchina.io`（8se 的 MP4）、`knit.bid`
（LoveCutes 的 HLS 与被改写的分片）；播放列表里读到的每一跳都会重新校验，并带上源站的
`Referer`（`knit.bid` 没有它会 403）。加密的 HLS 不代理，`has_video` 为真但没有可直接解析的
地址（第三方播放器 iframe、VIP 视频）时也不会给播放器。

### 安全边界（重要）

- **没有匿名模式**，必须带 API key。
- 登录走 `POST /api/session` 换成 HttpOnly + SameSite=Strict 的签名 cookie，原因是 `<img>`
  请求带不了 `Authorization` 头；同时仍然接受 `Authorization: Bearer` 和 `X-API-Key`。
  Nuxt 代理会转发 cookie，因此 SSR 和 `<img>` 都能通过鉴权。
- `--allowed-host` / `--allowed-origin` 只保护 MCP 传输，**不保护 API**。对外暴露时请在
  反向代理上终止 HTTPS、加限流，并开 `--web-secure-cookie`。
- `/api/img` 是图片代理，目标 URL 必须命中源站 allowlist（与 `fetch_image` 同一套
  `Http` 校验），所以它不能被当成任意 URL 的开放代理。`/api/video*` 同理，且用的是
  更窄的视频 host 表，重定向每一跳都会重新校验。
- 单图上限 40 MiB，超限直接拒绝，不会整张读进内存。
- 反向代理把 `/api/`（以及可选的 `/mcp`）转到 Python，其余路径转到 Nuxt：

```nginx
location /api/ { proxy_pass http://127.0.0.1:8000; proxy_set_header Host $host; }
location /mcp   { proxy_pass http://127.0.0.1:8000; proxy_set_header Host $host; }
location /      { proxy_pass http://127.0.0.1:3000; proxy_set_header Host $host; }
```

### 数据目录

```text
<data-dir>/
├── cosplaytele.sqlite3   # 收藏、历史、下载任务
├── images/               # 图片代理缓存（按变体 + 内容哈希分桶，LRU 淘汰）
└── downloads/<source>/<slug>/
```

数据库结构固定在 `schema.sql`（带 `PRAGMA user_version`）。启动时会把实际库结构与之比对：
版本或表/索引布局不一致、或文件本身读不出来，就直接删库重建，并在日志里留一条 warning。
库里的收藏和历史因此会丢失，这是有意的——结构漂移后继续用旧库只会更难排查。

## 源

| id | 站点 | 热门 | 最新 | 搜索 |
| --- | --- | --- | --- | --- |
| `cosplaytele` | https://cosplaytele.com | 页脚「Popular Cosplay」组件 | HTML 归档 `/page/N/` | HTML `?s=` |
| `hentaicosplay` | https://hentai-cosplay-xxx.com | `/ranking/` 及 like/bookmark 等 | `/search/` | `/search/keyword/` |
| `everia` | https://everia.club | 无 | Cosplay 等分类 REST | WP REST |
| `misskon` | https://misskon.com/tag/cosplay/ | 无 | WP REST `tags=cosplay` | WP REST |
| `fourkhd` | https://www.4khd.com | 分类 `popular` | `orderby=date` | WP REST |
| `kiutaku` | https://kiutaku.com | `/hot` | `/?start=` | `?search=` |
| `cup2d` | https://cup2d.com | 无 | WP REST | WP REST |
| `beauty3600000` | https://3600000.xyz | HTML `/tag/cosplay/` | 无 | 无（`?s=` 与 WP REST 均触发 PHP 内存错误） |
| `foamgirl` | https://foamgirl.net/cosplay | `/cosplay` | 无 | `?s=` |
| `ososedki` | https://ososedki.com | `/api/albums?type=top` | `/api/albums` | `type=search` |
| `mitaku` | https://mitaku.net | `/category/ero-cosplay/` | 无 | `?s=` |
| `lovecutes` | https://www.lovecutes.com/type/6/ | Cosplay 分类（`type/6`） | 无 | 全站搜索后仅保留 Cosplay 分类 |
| `simplycosplay` | https://www.simply-cosplay.com | `/sets?sort=hot` | `/sets?page=N` | `/search?q=&type=set` |
| `jjcos` | https://jjcos.com/tag/HSQ2151O0wZ/ | Cosplay 标签归档 | 无 | `/api/index.html` 标题过滤 |
| `buondua` | https://buondua.com/tag/cosplay-10688 | Cosplay 标签归档 | 无 | `?search=` |
| `xasiat` | https://www.xasiat.com/albums/categories/cosplay/ | `sort_by=album_viewed_week` | `sort_by=post_date` | `/search/search/` |
| `baobua` | https://baobua.net/category/Cosplay | Cosplay 分类归档 | 无 | 全站 `?s=` |
| `coswives` | https://coswives.com | `/popular` 按 `view_count` 排行（固定 24 条，无分页） | `/?page=N` 归档 | `/?q=` |
| `pixibb` | https://cosplay.pixibb.com | 无（按日期归档） | WP REST `categories=10` | WP REST `search=` |
| `eightse` | https://8se.me/photos/tag/cosplay | Cosplay 标签归档 | 无 | 无（`/search.html` 结果由前端脚本渲染） |
| `galleryepic` | https://galleryepic.com/en/cosplays/1 | 无（按日期归档，365 页以上） | 同左，`/en/cosplays/N` | coser 名过滤 `/en/cosers/1?coserName=`，再取该 coser 的套图 |
| `nshens` | https://nshens.com/web/tag/cosplay | `/api/embed/getPostList?slug=cosplay` | 同左，`page=N` | 无（`/api/embed/search` 参数未公开，`supports_search=false`） |
| `chinesehottie` | https://www.chinesehottie.com/blog/category/cosplay | `/api/mobile/getpostlist?slug=cosplay` | 同左，`page=N`；视频走 `getcvpostlist` | 无（站内搜索由前端脚本渲染，`supports_search=false`） |
| `cosplay3x` | https://cosplay3x.com/blog | 无（按日期归档） | WP REST `/blog/page/N` 对应 `?page=N` | WP REST `search=` |
| `cosblay` | https://cosblay.com/category/cosplay | 无（Cosplay 分类按日期归档） | WP REST `categories=13` | WP REST `search=`（仍锁 `categories=13`） |
| `wnacg` | https://www.wnacg.com/albums-index-cate-3.html | 「寫真 & Cosplay」分类归档 | 全站 `/albums-index-page-N.html` | `/search/?q=&f=_all` |

## 工具

- `list_sources`：源目录
- `open_url(url, offset=0, limit=20)`：从完整帖子 URL 按域名选源并打开图集
- `search(query, source=all, page=1, category?, exclude_ai=true)`：按站点真实接口搜索。`source=all` 时并行查全部源，结果按源交错排列
- `browse(source, sort=popular|latest, page=1, query?, category?, period?, exclude_ai=true)`：排行 / 最新；只带 `category` 时按该分类列出，不走关键词搜索；带 `query` 时走该源搜索。`period` 仅部分源的热门有效：CosplayTele 为 `last24hours|last7days|last30days|all`，Hentai Cosplay 为 `day|week|month|year`。CosplayTele 的 WordPress 排行 REST 接口当前整站 500，源改为抓站内 HTML；所有 `period` 都回落到同一个「Popular Cosplay」精选组件，不再区分时间窗
- `browse_tag(source, tag, page=1, exclude_ai=true)`：按标签列出
- `related(source, path, page=1, exclude_ai=true)`：相近套图。CosplayTele 走 Contextual Related Posts；其余源用图集第一个标签
- `get_gallery(source, path, offset=0, limit=20)`：详情和图片 URL。默认只回前 20 张加 `image_count`；`limit=0` 只回元数据。`path` 用列表或搜索结果里的 `path`，也接受完整帖子 URL。`image_assets` 为每个 `image_urls` 条目附带源站要求的请求头；可能带 `download_urls`、`has_video`、`video_assets`。`video_assets` 里的 `kind` 说明地址形态：`embed` 是 CosplayTele 的 cossora.stream 播放器页，`hls` 是 `.m3u8`，`mp4` 是可直接 Range 请求的整段文件（`nshens` / `chinesehottie` / `cosplay3x` / `8se` 的视频属于后两者，`lovecutes` 是 HLS），可选的 `poster` 是封面图。VIP 或第三方 iframe 的视频只留 `has_video=true`，不给 `video_assets`
- `fetch_image(source, path, index)`：按需取图集中的一张，按 `image_assets` 的请求头请求源站，并返回 MCP `ImageContent`。只拉取源站 allowlist 上的 URL；各源站外链的图床已加入 allowlist：CosWives 的 `coswives-cdn.b-cdn.net`、4KHD 的 `i0.wp.com`、Simply Cosplay 的 `images.sh-cdn.com`、Everia / 3600000 Beauty 的 `reiobox.top`、JJCOS 的 `i1.wp.com`、Cup2D / BaoBua 的 `blogger.googleusercontent.com`、PixiBB 的 `pixibb.com`（`imgx002` / `imgx006` / `images01` 等多组子域轮换）、8se 的 `xchina.io`（`img.xchina.io`，必须带 `Accept: image/avif,image/webp,*/*`，否则 403）、Gallery Epic 的 `static.galleryepic.xyz`、紳士漫畫的 `t4.qy0.ru`（缩略图）与 `img5.qy0.ru`（内页原图，URL 带会过期的 `verify` 参数），配合 `Referer` 可直接取图。不写本地文件，不下载整套图集；单图上限 20 MiB，超限在缓冲前拒绝，较大的原图同样用 `image_assets`。
- `download_video(source, path, index=0, output_dir?)`：下载图集中的视频到本地文件（默认当前目录）。按 `video_assets[index].kind` 分派：`mp4` 直接流式落盘；`hls` 与 CosplayTele 的 cossora.stream 播放器（`embed`，服务端解密其 AES-256-CBC 加密的 `index.m3u8`）流式拼接分片，并用 `ffmpeg` 转封装为 MP4（未安装 ffmpeg 时保留 `.ts`）。只返回本地文件路径、大小、mime 和分片数，不返回视频二进制；`output_dir` 可指定输出目录。`has_video` 为真但没有 `video_assets` 时明确报错，不会静默返回空文件。

列表项在源站提供时带 `tags`、`published_at`、`image_count`、`has_video`。没有的字段为 `null` / 空列表，不会为凑字段再打详情。年龄语义容易被误判的制服主题词（如 `JK`、`校服`、`制服`、`school girl`、`school uniform`、`after school`）会在标题和标签中追加 `(18+)`；路径、搜索词和源站原始标识不变。

CosplayTele 的 `category` 除表内 slug 外，也接受模特/作品分类 slug（如 `byoru`）。Hentai Cosplay 热门 `category` 为排行种类：`like`、`bookmark`、`download`、`tag`、`keyword`、`images`。OSOSEDKI `category=cosplays` 列出角色目录，再把名字交给 `browse_tag`。Simply Cosplay 改版后没有分类页，带 `category` 会直接报错，请改用 `browse_tag`。PixiBB 只有 Cosplay 分类（id 10），其他 `category` 直接报错；8se 的 `category` 就是标签 slug（默认 `cosplay`），`browse_tag` 同样按站内 slug 取 `/photos/tag/<slug>`，不是中文标签名；Gallery Epic 没有分类页，`category` 会报错，搜索只匹配 coser 名。

`exclude_ai` 默认开启。只认明确 AI 标记，避免误伤 `Ai Yamada`、`Ai Hoshino` 这类名字：

| 源 | AI 标记 |
| --- | --- |
| CosplayTele | 标题/路径/标签命中 `ai-art`、`ai-generated`、`ai-enhanced`（原 `ai-art` 分类 REST 已失效，改由 HTML 结果打标） |
| Hentai Cosplay | 标题 `(AI Generated)` / `(AI Enhanced)`，路径 `*-ai-generated*`，标签 `ai-generated` / `ai-enhanced` |
| MissKon | 标签 `ai-generated`，搜索用 `tags_exclude` |
| Cup2D | 分类 `ai-art` / `aimodel`，搜索用 `categories_exclude` |
| OSOSEDKI | 标题里的 `ai-generated`，无独立分类 |
| Mitaku | 无 AI 标签页，只能靠标题/路径 |
| 其余新源 | 标题/路径/标签命中 `ai-art`、`ai-generated`、`ai-enhanced` |

结果里带 `is_ai`。`get_gallery` 仍会返回 AI 图集，只打标不拦截。

搜索实现：

| 源 | 接口 |
| --- | --- |
| CosplayTele | HTML `?s=`；分类走 `/category/<slug>/`，标签走 `/tag/<slug>/`（WP REST 整站 500 后不再依赖） |
| Everia / Cup2D | `/wp-json/wp/v2/posts?search=` |
| 4KHD | `/index.php?rest_route=/wp/v2/posts` |
| Hentai Cosplay | `/search/keyword/<kw>/` |
| MissKon | WP REST `search=`，默认浏览 tag `cosplay` |
| Kiutaku | `?search=` |
| FoamGirl | `/?s=`，默认浏览 `/cosplay` |
| OSOSEDKI | `/api/albums?type=search` |
| Mitaku | `/?s=` |
| Simply Cosplay | `/search?q=&type=set`（全站搜索按名称匹配，再只看 set 结果） |
| JJCOS | `/api/index.html` 缓存后按标题/链接/标签过滤 Cosplay；默认浏览 Cosplay 标签 |
| Buon Dua | `?search=`；默认浏览 `/tag/cosplay-10688` |
| Xasiat | `/search/search/` XHR block；`category=cosplay` 时按标题/路径过滤；默认浏览 Cosplay 相册分类 |
| BaoBua | 全站 `/?s=`（无法锁到 Cosplay 分类）；默认浏览 `/category/Cosplay` |
| CosWives | `/?q=`；分类 `/?category=Sinful|Lewd|Innocent`；标签 `/?tag=<标签>`；列表与详情数据来自 Next.js RSC flight 内嵌 JSON |
| PixiBB | WP REST `search=`，始终附加 `categories=10`（Cosplay 分类 id）；标签走 `/wp-json/wp/v2/tags` 取 id 再 `tags=` |
| Gallery Epic | 站点没有关键词搜索，只有 coser 名过滤 `/en/cosers/1?coserName=`；命中后再取该 coser 的套图页 |
| 8se | 无。`/search.html?keyword=` 的命中由前端脚本渲染，HTML 里没有结果；改用 `browse_tag` 浏览 `/photos/tag/<slug>` |
| CosBlay | WP REST `search=`，始终附加 `categories=13`（Cosplay 分类 id，启动时按 slug 解析）；标签走 `/wp-json/wp/v2/tags` 取 id 再 `tags=` |
| 紳士漫畫 | `/search/?q=&f=_all&syn=yes&s=create_time_DESC`；`browse_tag` 回落到该搜索 |

资源：`sources://catalog`、`gallery://{source}/{+path}`。提示词：`find_gallery`。

源适配修复：MissKon 详情改走 WP REST `content.rendered`，不再翻 `<!--nextpage-->` 分页（分页页会混入「Go to page 1」横幅并重复图片，导致 `image_count`/索引错乱）；4KHD 全尺寸图恢复为原始 `i0.wp.com/pic.4khd.com` URL（`img.uuss.uk` 已失效、404 且不在 allowlist），并加入 allowlist，`fetch_image` 可直接取图；Xasiat 单图常超 20 MiB，取图改为流式读并在缓冲前按上限拒绝，避免整张大图进内存；Simply Cosplay 站点已改版为 Next.js 服务端渲染，旧 API（`api.simply-porn.com`，域名已无 A 记录）与 `/gallery/new/<slug>`、`/image/<slug>` 路径全部失效，源改为抓 HTML：列表走 `/sets`（热门 `?sort=hot`）、搜索走 `/search?q=&type=set`、标签走 `/tags/<slug>`（单页，`?page=2` 返回 404）、详情走 `/sets/<slug>`（`.film` 胶片条取全尺寸图，JSON-LD `ImageGallery` 兜底），图片 CDN 变为 `images.sh-cdn.com` 并加入 allowlist；Everia、JJCOS、Cup2D、BaoBua、3600000 Beauty 的正文图片托管在站外（`reiobox.top`、`i1.wp.com`、`blogger.googleusercontent.com`），已按源声明 `extra_hosts` 加入 allowlist；Kiutaku / BuonDua 的分页控件用 `href="javascript:;"` 表示禁用，翻页前按站点域名过滤，避免 `OutboundUrlError`；LoveCutes 详情分页的 `?ajax=1` JSON 接口已下线，改为直接解析第 N 页 HTML；BaoBua 改从 `/tag/cosplay/` 取热门，`/category/cosplay/` 被 Cloudflare 缓存成 0 字节；Mitaku / Kiutaku 的纯视频帖（标题带 `(Video)`）返回 `has_video=true` 的空图集而非报错；MissKon、Mitaku、JJCOS 的 `browse_tag` 在标签归档不存在时回退到搜索。新增的 PixiBB 走 WP REST：列表 `categories=10`，详情用 `?slug=<slug>` 一次拿到整篇 `content.rendered`（HTML 详情页需要 `?/2/` 翻页），图片在 `imgx002` / `imgx006` / `images01` 等多组 `pixibb.com` 子域轮换，因此 allowlist 收 `pixibb.com` 整域；Gallery Epic 是 Next.js，列表卡片是 `/en/cosplays/N` 上的 `<a href="/en/cosplay/<id>">`，详情图片 UUID 藏在 RSC flight 的 `"cosplay":{...,"images":[...]}` 里，拼成 `https://static.galleryepic.xyz/image/<uuid>`，站点没有关键词搜索，只有 `/en/cosers/1?coserName=` 的 coser 名过滤；8se 的列表是 `.list.photo-list .item.photo`，详情 `_600x0.webp` 缩略图按同级序号换成 `.jpg` 取原图（`og:image` 也是这套命名），详情每页 18 张、按 `/photo/id-<hash>/N.html` 翻页，`img.xchina.io` 不带 `Accept: image/avif,image/webp,*/*` 会返回 403，`/search.html?keyword=` 的结果由前端脚本渲染、HTML 里没有命中，故 `supports_search=false`。

新增三个源：`nshens` 与 `chinesehottie` 都是 Nuxt，数据只在各自的 `/api/embed`、`/api/mobile` JSON 接口里。`nshens` 列表按分类 slug 取 `getPostList`（热门同为归档），详情 `getPost?slug=` 只覆盖图片帖，视频帖要走 `getCvPost?id=`，因此列表项把数字 `postId` 写进 `path`（`/post/<postId>/<slug>`），详情先试 `getCvPost` 再退回 `getPost`；图片接口默认每页 3 张，靠 `n=100` 才一次拿全，仍需要时按 `p=N` 翻。`chinesehottie` 的路径是 `/blog/archives/<postId>`，`getpost?id=&pageSize=100` 最多回 100 张，超出按 `page=N` 继续取。两站的 VIP 视频只给 `videoid`/封面，`needVip=0` 才有直链，所以只把直链放进 `video_assets`，其余留 `has_video`。`cosplay3x` 是 WordPress，列表走 WP REST，详情必须抓渲染后的 HTML：REST 只有 Blogger CDN 预览图，`data-c3x-original` 只在页面里，视频则在 `<video><source src=*.mp4>`，因此详情解析 `.entry-content img` 与 `video source`，源站视频 CDN 加进视频 allowlist。`coserslove` 除首页外的路径对服务端一律返回 Cloudflare `Just a moment...`（403），没有引入浏览器依赖，先不接。

新增两个源：`cosblay` 是 WordPress，列表与搜索都走 WP REST，Cosplay 分类 id（13）启动时按 slug 解析后缓存，详情抓渲染页（`div.entry-content img` 取 `c1.cosblay.com` 原图，`span.tags-links a` 取标签，`time.entry-date` 取日期）；`wnacg` 是漫畫/寫真站，只接「寫真 & Cosplay」（`cate-3`）这一分类，列表项是 `li.gallary_item`，`path` 存 `/photos-index-aid-<aid>.html`，详情有两段：标题、标签、日期在 `photos-index-aid-<aid>.html`，内页原图 URL 全在 `photos-item-aid-<aid>.html` 的 `mReader.initData({"page_url":[...]})` 里（`img5.qy0.ru`，带会过期的 `verify` 参数，所以每次打开都重新取）。该站默认返回移动版精简模板，会丢掉标签和日期，因此请求显式带桌面 `User-Agent`。另外修正了 Kiutaku / BuonDua 的两个解析问题：标签块在页头页脚各出现一次导致重复，改为去重；分页链接里的 `?page=1` 与首页是同一页，会让抓取误以为还有下一页（`image_count` 变 `null`、`has_more_images` 永远为真），改为按「路径 + 页码」去重。BuonDua 的标题里写着「3 videos」，但页面里既没有 `<video>` 也没有 mp4，视频是原店铺的元数据，因此不再从标题推断 `has_video`；同时补上 `div.article-info` 的日期解析。

视频不再只有 cossora：`VideoAsset` 增加 `kind`（`embed` / `hls` / `mp4`）与封面 `poster`，`download_video` 按 kind 分派，直接 MP4 用流式落盘不读内存；网页端新增 `/api/video`（MP4，转发 Range）、`/api/video/playlist`（解析 embed 或主播放列表，把分片改写成代理地址）、`/api/video/segment` 三个端点，前端用 hls.js 播放（Safari 走原生 HLS），图集页顶部内嵌播放器，下载按钮只在真有 `video_assets` 时出现。

逐源复查后补上两处本来能在线播放、却只标了 `has_video` 的视频：`8se` 详情页把整页 MP4 写在 `var domain = "https://img.xchina.io"; var videos = [{"url":"/photos/<hash>/00001.mp4",...}]` 里，`<video>` 只是播放器外壳，现在直接解析这份列表（一页常有一到七十多个 MP4），并把 `xchina.io` 加进视频 allowlist；`lovecutes` 的播放器由脚本填充，服务端唯一可靠来源是 JSON-LD 的 `VideoObject.contentUrl`（`https://media.knit.bid/play/<id>.m3u8`），现在按它生成 `hls` 资产，播放列表与分片都带源站 `Referer`（缺了会 403），`knit.bid` 因此进视频 allowlist。HLS 解析链路（`media_playlist` / `resolve_segments` / `download_segments`）改为透传 `headers`，下载也会带上同样的 `Referer`。

PixiBB 的 WordPress REST 改版后对 `/wp-json/wp/v2/*` 一律回 403（`wp-json/` 根仍是 200），列表、搜索与详情全部失效；改用 `index.php?rest_route=/wp/v2/posts` 这条等价路由后恢复正常。另外 `/?rest_route=` 这种把路由写在查询串里的形式会在客户端合并其他查询参数时丢掉路由，所以统一走 `index.php`。复查确认下列源的视频只是标题里的计数或付费下载包，页面里没有可播放地址，继续只保留 `has_video`：MissKon、Xasiat、Kiutaku、Mitaku、BuonDua、CosWives（`turbo.cr` 的播放器由混淆脚本现场生成地址）、Gallery Epic（视频只在付费下载中）、nshens / chinesehottie 的 VIP 视频。

## 开发

克隆仓库后用 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest
uv run mcp dev src/cosplaytele_mcp/server.py
```

格式化：

```bash
uv run ruff format src tests
uv run ruff check --fix src tests
```

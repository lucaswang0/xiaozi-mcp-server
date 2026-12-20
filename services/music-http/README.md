# 小智音乐 API 服务

为小智（xiaozhi）ESP32 固件提供音乐检索与音频流的最小 HTTP 服务。

固件侧代码：`main/boards/common/esp32_music.cc` 的 `Esp32Music::Download()`。

## 架构链路

```
设备 (ESP32)
  -> https://music.covid.ccwu.cc/stream_pcm?song=..&artist=..
  -> Cloudflare
  -> cloudflared tunnel (systemd: cloudflared)
  -> http://localhost:2233            <- 本服务
  -> 返回 JSON，其中 audio_url / lyric_url 是绝对地址
设备
  -> <MUSIC_BASE_URL>/audio/..   音频流（id3/mp3）
  -> <MUSIC_BASE_URL>/lyrics/..  LRC 歌词
```

`audio_url` / `lyric_url` 的基址由 `MUSIC_BASE_URL` 决定：走公网时为 `https://music.covid.ccwu.cc`，局域网直连时为本机地址。**本机设备在外网，`run.sh` 注入的是 `https://music.covid.ccwu.cc`**，因此返回公网地址，设备经 Cloudflare 回源拉流。

本服务**不播放音频**，只负责按歌名在本地曲库里定位文件，返回可访问的 URL。

## 文件

| 路径 | 说明 |
|---|---|
| `/opt/xiaozi/mcp-client/services/music-http/music_http_server.py` | HTTP 服务入口：路由、Range、ffmpeg 转码与缓存，仅用标准库 |
| `/opt/xiaozi/mcp-client/services/music-http/music_library.py` | 曲库层：索引、歌名匹配、`audio_url` / `lyric_url` 生成，仅用标准库；`mcp_tools/music_tool.py` 与 HTTP 服务共用这一层 |
| `/opt/xiaozi/mcp-client/logs/music_http.log` | 运行日志 |
| `/opt/xiaozi/mcp-client/var/cache/music-http/` | 转码缓存，`MUSIC_CACHE_DIR` 指向此处，上限 3 GB |
| `/mnt/nas/media/audio` | 曲库根目录，默认 `MUSIC_ROOT` |

本服务已并入 `/opt/xiaozi/mcp-client`，与云端 MCP 网关（`mcp_pipe.py`）共用同一部署目录：

```
/opt/xiaozi/mcp-client/
├── mcp_pipe.py                  云端 MCP 网关
├── mcp_config.json              MCP server 配置
├── run.sh                       统一管理脚本（start/stop/restart/status）
├── mcp_tools/                   MCP 工具（music_tool.py、image_search_tool.py、calculator_tool.py）
├── services/music-http/         本服务（music_http_server.py + music_library.py）
├── logs/                        运行日志
└── var/cache/music-http/        转码缓存
```

## 依赖

- Python 3（已验证 3.12.3），只用标准库；`run.sh` 用项目 venv 的 python3 启动，换成系统 python3 也能跑
- `ffmpeg`（已验证 6.1.1），用于把 flac/wav/ogg 实时转成 MP3

固件只有 MP3 解码器（`MP3Decode`），所以非 MP3 文件必须转码，否则即使返回也播不出声音。

## 启动 / 停止

推荐用统一脚本（同时管理 `mcp_pipe.py`）：

```bash
/opt/xiaozi/mcp-client/run.sh start|stop|restart|status
```

只操作本服务时：

```bash
# 启动（环境变量与 run.sh 保持一致，缺 MUSIC_BASE_URL 会返回内网地址）
cd /opt/xiaozi/mcp-client
MUSIC_ROOT=/mnt/nas/media/audio MUSIC_BASE_URL=https://music.covid.ccwu.cc \
MUSIC_CACHE_DIR=$PWD/var/cache/music-http \
setsid -f ../xiaozi_venv/bin/python3 services/music-http/music_http_server.py \
  >> logs/music_http.log 2>&1 < /dev/null &

# 查状态
ss -tln | grep 2233
curl -s http://127.0.0.1:2233/health

# 停止（先拿 PID，避免 pkill 误匹配 SSH 自己的命令行）
pgrep -af 'python3 music_http_server.py'
kill <pid>
```

**本服务目前是 nohup 方式运行，机器重启后不会自动恢复**，需要重新执行 `run.sh start`。若希望开机自启，可注册 systemd（`Restart=always`）。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MUSIC_ROOT` | `/mnt/nas/media/audio` | 曲库根目录 |
| `MUSIC_HTTP_PORT` | `2233` | 监听端口，必须与 cloudflared ingress 一致 |
| `MUSIC_BASE_URL` | `https://music.covid.ccwu.cc` | 生成 audio_url/lyric_url 用的基址 |
| `MUSIC_TRANSCODE_BITRATE` | `128k` | 转码输出码率（本机当前 `192k`） |
| `MUSIC_MAX_MP3_KBPS` | `192` | 超过该码率的 MP3 也会转码；`0` 表示 MP3 一律原样输出 |
| `MUSIC_CACHE_DIR` | `<服务目录>/cache` | 转码缓存目录（本地盘，NAS 只读不可写）；`run.sh` 注入 `/opt/xiaozi/mcp-client/var/cache/music-http` |
| `MUSIC_CACHE_MAX_GB` | `3` | 缓存上限，超出按最旧淘汰；`0` 表示不限制 |

表里是代码内的兜底默认值；**实际取值以 `run.sh` 的 `export` 为准**，它同时启动本服务和 `mcp_pipe.py`，因此两处看到的 `MUSIC_ROOT` / `MUSIC_BASE_URL` 一致。本机设备在外网，基址为 `https://music.covid.ccwu.cc`（经 Cloudflare 回源）；若设备在同一局域网，可改成本机地址绕开隧道。

## 转码与缓存

固件只有 MP3 解码器，而公网链路的瓶颈在带宽与 RTT，所以曲库按下面规则统一处理：

| 源 | 处理 |
|---|---|
| MP3，码率 ≤ `MUSIC_MAX_MP3_KBPS` | 原样输出，支持 Range |
| MP3 > 阈值（本机全库 320 kbps） | 转成 `MUSIC_TRANSCODE_BITRATE` |
| `.flac` / `.wav` / `.ogg` | 转成 `MUSIC_TRANSCODE_BITRATE` |

码率判定读首帧 MPEG 头（先跳过 ID3v2，封面常上百 KB），结果按 `size+mtime` 缓存，不额外调用 ffprobe。

- **首次播放**：`Transfer-Encoding: chunked` 边转边发，不支持 Range，首字节受 ffmpeg 启动影响；同时写入缓存目录（`*.part` → 原子 rename，半截文件不缓存）。
- **再次播放**：命中缓存，按普通 MP3 输出，支持 `Range`/`206`，TTFB 与本地磁盘一致。

`audio_url` 末尾带 `?v=<码率>`，改码率后 Cloudflare 的旧缓存会自动失效，不会继续下发上一版音频。

## 端点

### `GET /stream_pcm?song=<歌名>&artist=<歌手>`

按歌名检索，`artist` 可选。返回（示例即当前实际返回）：

```json
{
  "success": true,
  "artist": "BEYOND",
  "title": "光辉岁月",
  "audio_url": "https://music.covid.ccwu.cc/audio/.../BEYOND-%E5%85%89%E8%BE%89%E5%B2%81%E6%9C%88.mp3",
  "lyric_url": "https://music.covid.ccwu.cc/lyrics/.../BEYOND-%E5%85%89%E8%BE%89%E5%B2%81%E6%9C%88.lrc"
}
```

未命中时返回 `{"success": false, "message": "not found", "audio_url": ""}`（HTTP 200，固件据此提示"没有找到歌曲"）。

匹配规则：

匹配前先对歌名和候选标题做规范化，去掉空格、点、下划线、短横线、中点等装饰字符，因此 `周杰伦 - .晴天` 与 `晴天` 会被视为同一标题。

优先级从高到低：

1. 标题（按 `歌手-标题` 拆分出的后半段）与歌名规范化后完全相同
2. 标题包含歌名
3. 整个文件名包含歌名
4. 相对路径包含歌名

同级时 **MP3 优先**（避免无谓转码），再取文件名较短的。传了 `artist` 时，文件名或路径必须包含该歌手，否则直接跳过。

文件名约定为 `歌手-歌名.mp3`，`artist`/`title` 字段据此拆分。

### `GET /audio/<相对 MUSIC_ROOT 的路径>`

音频流。

- 低码率 `.mp3`：原样输出，支持 `Range` / `206` / `Accept-Ranges`
- 超过 `MUSIC_MAX_MP3_KBPS` 的 `.mp3` 与所有 `.flac` / `.wav` / `.ogg`：见上面「转码与缓存」，首播为 `Transfer-Encoding: chunked` 且不支持 Range，之后命中缓存则同普通文件

固件的 HTTP 客户端实现了完整的 chunked 解析，因此转码流可正常播放。

### `GET /lyrics/<相对路径>.lrc`

歌词文本，`text/plain; charset=utf-8`。

### `GET /health`

```json
{"success": true, "tracks": 1559}
```

`tracks` 是启动时索引到的曲目数，可用来快速判断服务是否正常。

## 排查

**公网返回 502**

cloudflared 连不上 2233。检查：

```bash
ss -tln | grep 2233                     # 服务是否在跑
sudo journalctl -u cloudflared -n 30    # 看 "connection refused"
```

**返回 not found**

```bash
find /mnt/nas/media/audio -iname '*关键词*'
```

确认曲库里确实有这个文件。只有 `.lrc` 而没有音频文件时也会 not found（例如某首歌只有 flac 且已被排除的情况下）。

**设备有声但歌词不动 / 歌词对不上**

先确认 `/lyrics/..` 返回 200 且内容是 LRC 格式。服务端日志里每次解析都有一行：

```
Resolved song='光辉岁月' artist='BEYOND' -> 怀旧老歌100首.../BEYOND-光辉岁月.mp3
```

`tail -f /opt/xiaozi/mcp-client/logs/music_http.log` 对照设备串口的 `Request URL` 即可确认固件请求是否落到这里。

**转码很慢或 CPU 高**

ffmpeg 转码是单文件单进程，实际速度快于实时。若并发多台设备点播 flac，CPU 会上升，可考虑降低 `MUSIC_TRANSCODE_BITRATE` 或把常播曲目预转成 MP3。

## 与 cloudflared 的关系

ingress 由 Cloudflare 云端管理（remotely-managed tunnel），本地只有 token 文件 `/etc/cloudflared/token`，没有 `config.yml`。当前配置可通过本地 metrics 端点查看：

```bash
curl -s http://127.0.0.1:20241/config | python3 -m json.tool
```

关键项：

```json
{"hostname": "music.covid.ccwu.cc", "path": "/", "service": "http://localhost:2233"}
```

改端口或换域名必须同步修改 Cloudflare 侧的 ingress 配置，否则隧道仍会转发到旧地址。

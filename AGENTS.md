# AGENTS.md

本文件描述 `/opt/xiaozi/mcp-client` 在这台机器上的**实际部署状态**。上游 `README.md` 只讲 MCP 协议与通用用法，与本机部署有出入时，以本文件为准。

## 这是什么

两条彼此独立的链路，共用同一目录和同一个 Python 虚拟环境：

1. **云端 MCP 网关**：`mcp_pipe.py` 连接 `wss://api.xiaozhi.me/mcp/`，把 `mcp_tools/` 下的 MCP 工具暴露给小智云端 agent。
2. **音乐 HTTP 服务**：`services/music-http/music_http_server.py` 监听 `0.0.0.0:2233`，供 ESP32 设备拉取歌曲信息和音频流。

## 运行链路

```
MCP 工具链路
  小智云端 agent -> wss://api.xiaozhi.me/mcp/ -> mcp_pipe.py -> mcp_tools/*.py (stdio)

音乐播放链路
  ESP32 设备 -> https://music.covid.ccwu.cc/stream_pcm
             -> Cloudflare -> cloudflared tunnel -> http://localhost:2233
             -> services/music-http/music_http_server.py -> /mnt/nas/media/audio
```

设备侧对应代码在固件仓库 `main/boards/common/esp32_music.cc`（`Esp32Music::Download()`、`PlayAudioStream()`）。

## 目录职责

命名规则：`mcp_tools/*_tool.py` 是给小智云端 agent 调用的 MCP 工具（stdio 子进程）；`services/*/*_server.py` 是独立监听端口的 HTTP 服务；运行期产物统一放在 `logs/` 与 `var/`，不与被代码管理的文件混在一起。

```
mcp-client/
├── AGENTS.md                    本机部署说明（本文）
├── README.md                    上游项目说明
├── requirements.txt             Python 依赖
├── mcp_pipe.py                  云端 MCP 网关（上游文件，不改名）
├── mcp_config.json              网关要启动哪些 MCP 工具（相对本目录的路径）
├── run.sh                       统一管理脚本（启动前加载 .env）
├── .env                         MCP_ENDPOINT 凭据（git 忽略，不入库）
├── .env.example                 凭据模板（入库，只有占位符）
├── mcp_tools/                   MCP 工具，一个文件一个工具
│   ├── music_tool.py            ← 复用 services/music-http/music_library.py
│   ├── image_search_tool.py
│   └── calculator_tool.py       当前 disabled
├── services/
│   └── music-http/
│       ├── music_library.py     曲库层：索引、匹配、URL 生成（仅标准库，两入口共用）
│       ├── music_http_server.py 2233 端口的 HTTP 服务（仅标准库）
│       └── README.md            端点、匹配规则、排查
├── logs/                        运行期日志（git 忽略）
│   ├── mcp_pipe.log
│   └── music_http.log
└── var/cache/music-http/        转码缓存（git 忽略，上限 3 GB）
```

树中未列的 `__pycache__/` 是 Python 字节码缓存，运行时自动生成，git 忽略。

| 路径 | 职责 | 可否修改 |
|---|---|---|
| `mcp_pipe.py` | 上游 MCP 通信管道 | 不改，随上游更新 |
| `mcp_config.json` | MCP server 清单，`disabled: true` 的条目不会启动 | 可改 |
| `run.sh` | 统一管理脚本 `start` / `stop` / `restart` / `status`，启动时 `source .env` 取得 `MCP_ENDPOINT` | 谨慎修改 |
| `.env` | `MCP_ENDPOINT`（含云端 token），**git 忽略，禁止入库/外发** | 可改，勿提交 |
| `.env.example` | 凭据模板，入库版本只有占位符；新环境 `cp .env.example .env` 后填真实 token | 可改 |
| `mcp_tools/music_tool.py` | MCP 音乐工具（`list_music1` / `play_music1` / `next_music` / `prev_music` / `get_status`），索引、匹配、URL 生成全部复用 `services/music-http/music_library.py` | 可改 |
| `mcp_tools/calculator_tool.py` | 计算器工具，当前在 `mcp_config.json` 中为 `disabled: true` | 可改 |
| `mcp_tools/image_search_tool.py` | MCP 图片搜索工具（`search_images`），解析 Bing 图片搜索页，返回 320x320 JPEG 直链并逐个验证可无 Referer 下载；供模型调用设备端 `self.screen.preview_image` | 可改 |
| `services/music-http/music_library.py` | 曲库层：曲库索引、歌名匹配、`audio_url` / `lyric_url` 生成，仅标准库；被 HTTP 服务与 MCP 工具共同 import | 可改 |
| `services/music-http/music_http_server.py` | 音乐 HTTP 服务（2233），只管 HTTP 与 ffmpeg 转码，仅标准库 | 可改 |
| `services/music-http/README.md` | 该服务的详细说明（端点、匹配规则、排查） | 可改 |
| `logs/mcp_pipe.log` | `mcp_pipe.py` 的 stdout，进程正在写入 | **不要删除**，清理用 `: >` 截断 |
| `logs/music_http.log` | 音乐 HTTP 服务日志 | 可截断 |
| `var/cache/music-http/` | 转码缓存，由 `MUSIC_CACHE_DIR` 指定，上限 3 GB 自动淘汰 | 可删 |

`README.md` 来自上游项目，其中 Project Structure 一节描述的是原始仓库布局，与本机实际结构不同。

## 运行中的进程

```bash
pgrep -af 'mcp_pipe\.py|music_tool\.py|music_http_server\.py' | grep -v pgrep
```

正常状态应有：

- `/opt/xiaozi/xiaozi_venv/bin/python3 mcp_pipe.py`（cwd 为本目录）
- `python mcp_tools/music_tool.py`（由 `mcp_pipe.py` 以 stdio 拉起）
- `python3 music_http_server.py`（cwd 为 `services/music-http`）

`mcp_pipe.py` 通过 `mcp_config.json` 里的相对路径 `mcp_tools/music_tool.py` 启动子进程，因此它必须在**本目录**作为 cwd 运行，不能随意挪动路径。

## 启动与重启

```bash
/opt/xiaozi/mcp-client/run.sh start     # 拉起 2233 服务与 mcp_pipe.py，两者都 setsid 后台化
/opt/xiaozi/mcp-client/run.sh status    # 2233 健康检查 + 三个进程 PID
/opt/xiaozi/mcp-client/run.sh restart   # 先 stop 再 start
/opt/xiaozi/mcp-client/run.sh stop      # 先停 mcp_pipe（会带走 music MCP 子进程），再停 2233 服务
```

`start` 幂等，已在运行时只打印 PID；`status` 全部正常返回 0，否则返回 1；无参数等同于 `start`。进程识别同时校验命令行与工作目录，不会误杀别处的同名 `music_http_server.py`。

**只重启音乐 HTTP 服务**（不动 MCP 网关）：

```bash
ss -tln | grep 2233                        # 确认 2233 在听
pgrep -af 'music_http_server\.py'          # 拿到 PID
kill <pid>
/opt/xiaozi/mcp-client/run.sh start        # start 幂等，只会拉起已停的 2233 服务，mcp_pipe 已在跑会被跳过
```

不要绕过 `run.sh` 手工起服务：它按「命令行 + cwd」识别进程，手工在别的目录启动的实例 `run.sh stop/status` 都看不到。若确需手工启动，必须保持 cwd 为 `services/music-http`，并带上与 `run.sh` 一致的环境变量（`MUSIC_ROOT`、`MUSIC_BASE_URL`、`MUSIC_TRANSCODE_BITRATE`、`MUSIC_MAX_MP3_KBPS`、`MUSIC_CACHE_DIR`），否则 `MUSIC_BASE_URL` 缺失会返回内网地址、`MUSIC_CACHE_DIR` 缺失会把缓存放回代码目录。

**不要用 `pkill -f music_http_server.py` 通过 SSH 执行**：`ssh host 'pkill -f music_http_server.py'` 的命令行自身就包含该字符串，会连带杀掉 SSH 会话的 shell，表现为命令异常退出但目标进程还活着。先用 `pgrep` 拿 PID 再 `kill`。

服务不是 systemd 托管，**机器重启后需要手动执行 `run.sh`**，否则 Cloudflare 侧会返回 502。

## 改动约束

- **2233 端口不可随意更改**。cloudflared 的 ingress 是云端托管配置，规则为 `music.covid.ccwu.cc -> http://localhost:2233`。要换端口必须同步修改 Cloudflare 侧配置，否则隧道仍转发到旧地址。查看当前 ingress：

  ```bash
  curl -s http://127.0.0.1:20241/config | python3 -m json.tool
  ```

- **`MCP_ENDPOINT` token 只放 `.env`**，不要写回 `run.sh`、`mcp_config.json` 或任何会被提交的文件。`.env` 由 `.gitignore` 排除，仓库里只提交 `.env.example`（占位符）。写文档、贴日志时都要隐去 token。`run.sh` 在缺少 `MCP_ENDPOINT` 时会直接报错退出，不会静默用空端点启动。
- **`/mnt/nas/media/audio` 视为只读**，服务不写入曲库。
- **不要删除 `logs/mcp_pipe.log`**，`mcp_pipe.py` 的 stdout 指向它，删除会导致日志写入失败。需要清理时用 `: > logs/mcp_pipe.log` 截断。
- 改动 `mcp_config.json` 后需重启 `mcp_pipe.py` 才能生效。
- `MUSIC_ROOT` / `MUSIC_BASE_URL` **只在 `run.sh` 里设置**，`mcp_config.json` 不再覆盖（子进程靠 `os.environ.copy()` 继承）。改完需同时重启 2233 服务与 `mcp_pipe.py` 才生效。
- **不要编辑正在运行的 `run.sh`**：bash 按文件偏移边读边执行，内容一变就会在后续行报 `unexpected EOF` 并退出，连带杀掉 `mcp_pipe.py`。先 `kill` 再改，改完重新拉起。

## 验证

```bash
# 健康检查
curl -s http://127.0.0.1:2233/health

# 搜歌（中文必须 URL 编码：直接写 song=晴天，curl 发出的是原始 UTF-8，服务会回 400）
curl -s -G 'http://127.0.0.1:2233/stream_pcm' \
  --data-urlencode 'song=光辉岁月' --data-urlencode 'artist=BEYOND'

# 音频 Range（命中缓存的曲目返回 206；首播转码走 chunked，会返回 200）
curl -s -o /dev/null -w '%{http_code}\n' -H 'Range: bytes=0-1023' \
  '<上一步返回的 audio_url>'

# 公网链路（应返回 200 和同样的 JSON）
curl -s -G 'https://music.covid.ccwu.cc/stream_pcm' \
  --data-urlencode 'song=光辉岁月' --data-urlencode 'artist=BEYOND'

# 日志
tail -f /opt/xiaozi/mcp-client/logs/music_http.log
tail -f /opt/xiaozi/mcp-client/logs/mcp_pipe.log
```

`/health` 返回的 `tracks` 是启动时索引到的曲目数，当前 1559；进程状态用 `run.sh status` 一次看全三个进程。

## 已知限制

- 固件只有 MP3 解码器。超过 192 kbps 的源（本机 MP3 全为 320 kbps，另有 661 首 flac、244 首 wav）一律转成 192 kbps MP3：首播以 `Transfer-Encoding: chunked` 输出、**不支持 Range**，同时写入 `var/cache/music-http/`（上限 3 GB，按最旧淘汰）；命中缓存后按普通文件输出并支持 Range。
- 码率与缓存由 `run.sh` 的 `MUSIC_TRANSCODE_BITRATE` / `MUSIC_MAX_MP3_KBPS` / `MUSIC_CACHE_DIR` / `MUSIC_CACHE_MAX_GB` 控制。卡顿严重就把 `MUSIC_TRANSCODE_BITRATE` 与 `MUSIC_MAX_MP3_KBPS` 改成 `128k` / `128` 后 `./run.sh restart`；`audio_url` 带 `?v=<码率>`，Cloudflare 旧缓存会自动失效。
- 歌词按同名 `.lrc` 约定查找，与音频文件放在同一目录。
- 服务启动时一次性建立曲库索引，新增歌曲后需重启进程才能被检索到。
- 音乐 MCP 工具（`play_music1` 等）当前**未被设备实际使用**：设备走的是固件内置的 `self.music.play_song`，直连 `music.covid.ccwu.cc`。这两条路互不影响，修改时不要相互混淆。
- `mcp_tools/music_tool.py` 以 `sys.path` 方式 `import music_library`（即 `services/music-http/music_library.py`），**移动或改名 `music_library.py` 必须同步改 `music_tool.py` 的 `SERVICE_DIR`，否则 MCP 工具启动即失败**。两个入口只共享这一层代码，`music_http_server.py` 与 `music_tool.py` 互不导入，改其中一个不影响另一个启动。两边共用 `MUSIC_ROOT` / `MUSIC_BASE_URL` / `MUSIC_TRANSCODE_BITRATE`（统一在 `music_library.py` 读取），音频 URL 统一为 `<base>/audio/<相对路径>?v=<码率>`；曲库索引在进程启动时建立，重启 `mcp_pipe.py` 才会生效。

#!/usr/bin/env python3
"""曲库层：索引、歌名匹配、播放 URL 构建。

纯标准库。两个入口复用本模块，但彼此不互相导入：
  services/music-http/music_http_server.py   2233 端口的 HTTP 服务（常驻进程）
  mcp_tools/music_tool.py                    小智云端的 MCP 工具（stdio 子进程）

因此改 HTTP 服务的实现不会影响 MCP 工具启动，反之亦然。

Env:
  MUSIC_ROOT              library root (default /mnt/nas/media/audio)
  MUSIC_BASE_URL          public base URL used to build audio_url/lyric_url
  MUSIC_TRANSCODE_BITRATE 输出码率，同时用作 audio_url 的 ?v= 缓存版本号
"""

import logging
import os
import posixpath
import re
import urllib.parse

MUSIC_ROOT = os.path.abspath(os.environ.get("MUSIC_ROOT", "/mnt/nas/media/audio"))
BASE_URL = os.environ.get("MUSIC_BASE_URL", "https://music.covid.ccwu.cc").rstrip("/")
TRANSCODE_BITRATE = os.environ.get("MUSIC_TRANSCODE_BITRATE", "128k")

# 固件只有 MP3 解码器：MP3 按码率决定是否转码，其余格式一律转码
AUDIO_EXTS = (".mp3", ".flac", ".wav", ".ogg")

logger = logging.getLogger("music")

# Relative paths (posix style) indexed at startup
TRACKS = []


def build_index():
  """Scan the library once at startup and cache relative paths."""
  global TRACKS
  found = []
  for root, dirs, files in os.walk(MUSIC_ROOT):
    dirs[:] = [d for d in dirs if not d.startswith(".")]
    for name in files:
      if os.path.splitext(name)[1].lower() not in AUDIO_EXTS:
        continue
      full = os.path.join(root, name)
      found.append(os.path.relpath(full, MUSIC_ROOT).replace(os.sep, "/"))
  TRACKS = sorted(found)
  logger.info("Indexed %d tracks under %s", len(TRACKS), MUSIC_ROOT)


def split_stem(stem):
  """Split 'ARTIST-TITLE' into artist and title; most files use that layout."""
  if "-" in stem:
    left, right = stem.split("-", 1)
    if left.strip() and right.strip():
      return left.strip(), right.strip()
  return "", stem.strip()


def normalize(text):
  """Drop decorations so '周杰伦 - .晴天' compares equal to '晴天'."""
  return re.sub(r"[\s._\-·・]+", "", text).lower()


def match_track(query, artist):
  """Return the best matching relative path, or None. MP3 wins over transcoded formats."""
  n_query = normalize(query)
  a = artist.strip().lower()
  if not n_query:
    return None

  best_path = None
  best_rank = None
  for rel in TRACKS:
    stem = posixpath.splitext(posixpath.basename(rel))[0]
    low_stem = stem.lower()
    low_rel = rel.lower()

    if a and a not in low_stem and a not in low_rel:
      continue

    file_artist, title = split_stem(stem)
    n_title = normalize(title)
    n_stem = normalize(stem)

    if n_title == n_query:
      score = 4
    elif n_query in n_title:
      score = 3
    elif n_query in n_stem:
      score = 2
    elif n_query in normalize(rel):
      score = 1
    else:
      continue

    rank = (score, 1 if low_rel.endswith(".mp3") else 0, -len(stem))
    if best_rank is None or rank > best_rank:
      best_path = rel
      best_rank = rank

  return best_path


def audio_url(rel):
  """Absolute URL handed to the device. v= 让 Cloudflare 缓存随码率变化失效。"""
  return f"{BASE_URL}/audio/{urllib.parse.quote(rel)}?v={TRANSCODE_BITRATE}"


def lyric_url(rel):
  """Absolute URL of the same-named .lrc, or '' when the track has no lyrics."""
  lyric_rel = posixpath.splitext(rel)[0] + ".lrc"
  if not os.path.isfile(os.path.join(MUSIC_ROOT, lyric_rel)):
    return ""
  return f"{BASE_URL}/lyrics/{urllib.parse.quote(lyric_rel)}"

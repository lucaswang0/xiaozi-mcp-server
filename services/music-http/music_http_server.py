#!/usr/bin/env python3
"""Minimal music API served behind cloudflared for the xiaozhi firmware.

Endpoints:
  GET /stream_pcm?song=<name>&artist=<name>
      -> JSON {success, artist, title, audio_url, lyric_url}
  GET /audio/<relative path>   -> audio stream, Range supported
  GET /lyrics/<relative path>  -> LRC text

The firmware asks /stream_pcm for a track, then streams the returned
audio_url and lyric_url itself, so both must be absolute URLs.

Sources above MUSIC_MAX_MP3_KBPS (and every flac/wav/ogg) are re-encoded to
TRANSCODE_BITRATE and cached on local disk, so the second play of a track is
served as a plain MP3 file with Range support.

Env:
  MUSIC_ROOT              library root (default /mnt/nas/media/audio)
  MUSIC_HTTP_PORT         listen port (default 2233, matches the cloudflared ingress)
  MUSIC_BASE_URL          public base URL used to build audio_url/lyric_url
  MUSIC_TRANSCODE_BITRATE output bitrate (default 128k)
  MUSIC_MAX_MP3_KBPS      re-encode MP3s above this bitrate (default 192, 0 = off)
  MUSIC_CACHE_DIR         transcode cache dir (default <this dir>/cache)
  MUSIC_CACHE_MAX_GB      cache size cap in GB (default 3, 0 = unlimited)
"""

import hashlib
import json
import logging
import os
import posixpath
import re
import shutil
import subprocess
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MUSIC_ROOT = os.path.abspath(os.environ.get("MUSIC_ROOT", "/mnt/nas/media/audio"))
PORT = int(os.environ.get("MUSIC_HTTP_PORT", "2233"))
BASE_URL = os.environ.get("MUSIC_BASE_URL", "https://music.covid.ccwu.cc").rstrip("/")
TRANSCODE_BITRATE = os.environ.get("MUSIC_TRANSCODE_BITRATE", "128k")
MAX_MP3_KBPS = int(os.environ.get("MUSIC_MAX_MP3_KBPS", "192"))
CACHE_DIR = os.path.abspath(os.environ.get(
  "MUSIC_CACHE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")))
CACHE_MAX_BYTES = int(float(os.environ.get("MUSIC_CACHE_MAX_GB", "3")) * 1024 ** 3)
FFMPEG = shutil.which("ffmpeg")

# The firmware decodes MP3 only. MP3 files below the bitrate cap are streamed
# as-is; everything else is transcoded to MP3 (and cached) with ffmpeg.
AUDIO_EXTS = (".mp3", ".flac", ".wav", ".ogg")
MIME_TYPES = {
  ".mp3": "audio/mpeg",
  ".flac": "audio/flac",
  ".wav": "audio/wav",
  ".ogg": "audio/ogg",
}

MPEG1_LAYER3_KBPS = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
MPEG2_LAYER3_KBPS = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)

logger = logging.getLogger("music")

CACHE_READY = False
_bitrate_cache = {}

# Relative paths (posix style) indexed at startup. Public so the MCP front-end
# in mcp_tools/music_tool.py can reuse the very same library listing.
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


def resolve_under_root(rel_path):
  """Map a URL path to a real file inside MUSIC_ROOT, or None."""
  rel = urllib.parse.unquote(rel_path).lstrip("/")
  full = os.path.abspath(os.path.join(MUSIC_ROOT, rel))
  if not full.startswith(MUSIC_ROOT + os.sep):
    return None
  return full if os.path.isfile(full) else None


def _unlink(path):
  try:
    os.remove(path)
  except OSError:
    pass


def _read_mp3_bitrate(full):
  """Bitrate (kbps) of the first valid MPEG Layer III frame, or None."""
  try:
    with open(full, "rb") as f:
      head = f.read(10)
      if len(head) == 10 and head[:3] == b"ID3":
        # 跳过 ID3v2：封面常上百 KB，只扫前 64KB 会找不到帧同步
        tag_size = ((head[6] & 0x7F) << 21 | (head[7] & 0x7F) << 14
                    | (head[8] & 0x7F) << 7 | (head[9] & 0x7F))
        f.seek(10 + tag_size)
      buf = f.read(64 * 1024)
  except OSError:
    return None
  for i in range(len(buf) - 4):
    if buf[i] != 0xFF or (buf[i + 1] & 0xE0) != 0xE0:
      continue
    version = (buf[i + 1] >> 3) & 0x03  # 3 = MPEG1, 2 = MPEG2, 0 = MPEG2.5
    layer = (buf[i + 1] >> 1) & 0x03    # 1 = Layer III
    index = (buf[i + 2] >> 4) & 0x0F
    if layer != 1 or index in (0, 15):
      continue
    table = MPEG1_LAYER3_KBPS if version == 3 else MPEG2_LAYER3_KBPS
    return table[index]
  return None


def mp3_bitrate_kbps(full):
  """Cached wrapper around _read_mp3_bitrate; invalidated by size/mtime."""
  try:
    st = os.stat(full)
  except OSError:
    return None
  stamp = (st.st_size, int(st.st_mtime))
  cached = _bitrate_cache.get(full)
  if cached and cached[0] == stamp:
    return cached[1]
  kbps = _read_mp3_bitrate(full)
  _bitrate_cache[full] = (stamp, kbps)
  return kbps


def needs_transcode(full):
  """True when the file has to be re-encoded to TRANSCODE_BITRATE."""
  ext = os.path.splitext(full)[1].lower()
  if ext == ".lrc":
    return False
  if ext != ".mp3":
    return ext in AUDIO_EXTS
  if MAX_MP3_KBPS <= 0:
    return False
  kbps = mp3_bitrate_kbps(full)
  return bool(kbps) and kbps > MAX_MP3_KBPS


def cache_file_for(full):
  """Cache path for the transcoded variant, or None when caching is off."""
  if not CACHE_READY:
    return None
  try:
    st = os.stat(full)
  except OSError:
    return None
  key = f"{full}|{st.st_size}|{int(st.st_mtime)}"
  digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
  return os.path.join(CACHE_DIR, digest + ".mp3")


def prepare_cache():
  """Create the cache dir, drop leftovers from a killed process, report writability."""
  global CACHE_READY
  try:
    os.makedirs(CACHE_DIR, exist_ok=True)
    for name in os.listdir(CACHE_DIR):
      if name.endswith(".part"):
        _unlink(os.path.join(CACHE_DIR, name))
    CACHE_READY = os.access(CACHE_DIR, os.W_OK)
  except OSError as exc:
    logger.warning("cache dir %s unusable: %s", CACHE_DIR, exc)
    CACHE_READY = False
  return CACHE_READY


def enforce_cache_limit():
  """Drop oldest cached tracks until the cache fits CACHE_MAX_BYTES."""
  if not CACHE_MAX_BYTES:
    return
  entries = []
  total = 0
  try:
    names = os.listdir(CACHE_DIR)
  except OSError:
    return
  for name in names:
    if not name.endswith(".mp3"):
      continue
    path = os.path.join(CACHE_DIR, name)
    try:
      st = os.stat(path)
    except OSError:
      continue
    entries.append((st.st_mtime, st.st_size, path))
    total += st.st_size
  if total <= CACHE_MAX_BYTES:
    return
  for _, size, path in sorted(entries):
    _unlink(path)
    total -= size
    if total <= CACHE_MAX_BYTES:
      break
  logger.info("Cache trimmed to %.2f GB", total / 1024 ** 3)


class MusicHandler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  server_version = "XiaozhiMusic/1.0"

  def log_message(self, fmt, *args):
    logger.info("%s - %s", self.address_string(), fmt % args)

  def do_HEAD(self):
    self.handle_request(send_body=False)

  def do_GET(self):
    self.handle_request(send_body=True)

  def handle_request(self, send_body):
    parsed = urllib.parse.urlparse(self.path)
    path = parsed.path

    if path == "/stream_pcm":
      self.serve_stream_info(parsed, send_body)
    elif path.startswith("/audio/"):
      self.serve_media(path[len("/audio/"):], send_body)
    elif path.startswith("/lyrics/"):
      self.serve_media(path[len("/lyrics/"):], send_body)
    elif path == "/health":
      self.send_json(200, {"success": True, "tracks": len(TRACKS)})
    else:
      self.send_json(404, {"success": False, "message": "not found"})

  def serve_stream_info(self, parsed, send_body):
    params = urllib.parse.parse_qs(parsed.query)
    song = (params.get("song") or [""])[0].strip()
    artist = (params.get("artist") or [""])[0].strip()

    rel = match_track(song, artist)
    if not rel:
      logger.warning("No match for song=%r artist=%r", song, artist)
      self.send_json(200, {"success": False, "message": "not found", "audio_url": ""})
      return

    stem = posixpath.splitext(posixpath.basename(rel))[0]
    file_artist, title = split_stem(stem)
    # v= 让 Cloudflare 缓存随码率变化失效，否则换码率后仍会下发旧版本
    audio_url = f"{BASE_URL}/audio/{urllib.parse.quote(rel)}?v={TRANSCODE_BITRATE}"

    lyric_rel = posixpath.splitext(rel)[0] + ".lrc"
    lyric_url = ""
    if os.path.isfile(os.path.join(MUSIC_ROOT, lyric_rel)):
      lyric_url = f"{BASE_URL}/lyrics/{urllib.parse.quote(lyric_rel)}"

    logger.info("Resolved song=%r artist=%r -> %s", song, artist, rel)
    self.send_json(200, {
      "success": True,
      "artist": artist or file_artist,
      "title": title,
      "audio_url": audio_url,
      "lyric_url": lyric_url,
    })

  def serve_media(self, rel_path, send_body):
    full = resolve_under_root(rel_path)
    if not full:
      self.send_json(404, {"success": False, "message": "file not found"})
      return

    ext = os.path.splitext(full)[1].lower()
    if not needs_transcode(full):
      self.serve_file(full, ext, send_body)
      return

    cached = cache_file_for(full)
    if cached and os.path.isfile(cached):
      logger.info("Cache hit %s", full)
      self.serve_file(cached, ".mp3", send_body)
      return
    self.serve_transcoded(full, send_body, cached)

  def serve_file(self, full, ext, send_body):
    content_type = MIME_TYPES.get(ext, "application/octet-stream")
    if ext == ".lrc":
      content_type = "text/plain; charset=utf-8"

    size = os.path.getsize(full)
    start, end, status = 0, size - 1, 200

    range_header = self.headers.get("Range")
    if range_header:
      m = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
      if m:
        first, last = m.group(1), m.group(2)
        if first:
          start = int(first)
          if last:
            end = int(last)
        elif last:
          start = max(0, size - int(last))
        if size == 0 or start >= size:
          self.send_response(416)
          self.send_header("Content-Range", f"bytes */{size}")
          self.send_header("Content-Length", "0")
          self.end_headers()
          return
        end = min(end, size - 1)
        status = 206

    length = end - start + 1
    self.send_response(status)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(length))
    self.send_header("Accept-Ranges", "bytes")
    if status == 206:
      self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    self.send_header("Connection", "close")
    self.end_headers()

    if not send_body:
      return

    try:
      with open(full, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
          chunk = f.read(min(64 * 1024, remaining))
          if not chunk:
            break
          self.wfile.write(chunk)
          remaining -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
      logger.info("Client disconnected while streaming %s", full)

  def serve_transcoded(self, full, send_body, cache_to=None):
    """Transcode to MP3 with ffmpeg, stream it chunked and fill the cache."""
    if not FFMPEG:
      self.send_json(503, {"success": False, "message": "ffmpeg not available"})
      return

    self.send_response(200)
    self.send_header("Content-Type", "audio/mpeg")
    self.send_header("Transfer-Encoding", "chunked")
    self.send_header("Connection", "close")
    self.end_headers()

    if not send_body:
      return

    cmd = [
      FFMPEG, "-v", "error", "-nostdin", "-i", full,
      "-vn", "-acodec", "libmp3lame", "-b:a", TRANSCODE_BITRATE,
      "-f", "mp3", "pipe:1",
    ]
    logger.info("Transcoding %s to %s", full, TRANSCODE_BITRATE)

    try:
      proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
      )
    except OSError as exc:
      logger.error("Failed to start ffmpeg: %s", exc)
      return

    tmp = cache_to + ".part" if cache_to else None
    fh = None
    if tmp:
      try:
        fh = open(tmp, "wb")
      except OSError as exc:
        logger.warning("Cannot write cache %s: %s", tmp, exc)
        tmp = None

    complete = False
    try:
      while True:
        data = proc.stdout.read(16 * 1024)
        if not data:
          break
        if fh:
          fh.write(data)
        self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
        self.wfile.write(data)
        self.wfile.write(b"\r\n")
      self.wfile.write(b"0\r\n\r\n")
      complete = True
    except (BrokenPipeError, ConnectionResetError):
      logger.info("Client disconnected while transcoding %s", full)
    finally:
      if proc.poll() is None:
        proc.kill()
      rc = proc.wait()
      if fh:
        fh.close()
      if tmp:
        # 只有 ffmpeg 正常跑完才落盘，半截文件不缓存
        if complete and rc == 0:
          try:
            os.replace(tmp, cache_to)
            logger.info("Cached %s", cache_to)
            enforce_cache_limit()
          except OSError as exc:
            logger.warning("Cache rename failed for %s: %s", cache_to, exc)
            _unlink(tmp)
        else:
          _unlink(tmp)

  def send_json(self, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    self.send_response(status)
    self.send_header("Content-Type", "application/json; charset=utf-8")
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Connection", "close")
    self.end_headers()
    self.wfile.write(body)


def main():
  logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
  )
  build_index()
  if FFMPEG:
    logger.info("ffmpeg found at %s, transcode target %s", FFMPEG, TRANSCODE_BITRATE)
    if MAX_MP3_KBPS > 0:
      logger.info("MP3 sources above %d kbps will be re-encoded", MAX_MP3_KBPS)
    else:
      logger.info("MP3 sources are streamed untouched")
  else:
    logger.warning("ffmpeg not found, non-mp3 tracks will fail with 503")
  if prepare_cache():
    logger.info("Transcode cache at %s (cap %.1f GB)", CACHE_DIR, CACHE_MAX_BYTES / 1024 ** 3)
  else:
    logger.warning("Transcode cache disabled (%s not writable)", CACHE_DIR)
  server = ThreadingHTTPServer(("0.0.0.0", PORT), MusicHandler)
  server.daemon_threads = True
  logger.info("Serving music API on http://0.0.0.0:%d (base %s)", PORT, BASE_URL)
  server.serve_forever()


if __name__ == "__main__":
  main()

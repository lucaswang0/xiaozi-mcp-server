# music_tool.py
"""Music MCP server for remote xiaozhi devices.

Thin MCP front-end over the streaming service in services/music-http/music_http_server.py.
The library index, name matching and URL building are reused from that module,
so a track resolved here is exactly what the device gets when it calls
/stream_pcm directly.

The server does NOT play audio on this machine. Tools resolve tracks in the
local music library and return an HTTP URL; the xiaozhi cloud hands that URL to
the device, which streams and plays it itself.

Env (read by services/music-http/music_http_server.py):
    MUSIC_ROOT      library root (default /mnt/nas/media/audio)
    MUSIC_BASE_URL  public base URL of the HTTP service reachable from the device
"""
import logging
import os
import posixpath
import sys
import urllib.parse

from fastmcp import FastMCP

SERVICE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "services", "music-http"
)
sys.path.insert(0, SERVICE_DIR)
import music_http_server as music_http  # noqa: E402  shared index / matching / base URL

logger = logging.getLogger("MusicPlayer")

if sys.platform == "win32":
    sys.stderr.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")

mcp = FastMCP("MusicPlayer")

# Session state shared across tool calls; tracks are MUSIC_ROOT-relative paths
_playlist = []
_index = -1
_current = None

music_http.build_index()


def _to_file(rel):
    return os.path.join(music_http.MUSIC_ROOT, rel)


def _to_url(rel):
    return f"{music_http.BASE_URL}/audio/{urllib.parse.quote(rel)}"


def _track_info(rel):
    stem = posixpath.splitext(posixpath.basename(rel))[0]
    artist, title = music_http.split_stem(stem)
    return {"file": _to_file(rel), "artist": artist, "title": title, "url": _to_url(rel)}


def _reindex():
    """Sync _index with the position of _current inside _playlist."""
    global _index
    _index = _playlist.index(_current) if _current in _playlist else -1


def _select(rel):
    """Mark rel as current and return the payload dict handed to the device."""
    global _current
    _current = rel
    _reindex()
    info = _track_info(rel)
    logger.info("Selected track: %s -> %s", info["file"], info["url"])
    return {"success": True, **info, "index": _index}


def _resolve(query):
    """Resolve a query to a MUSIC_ROOT-relative path, or None.

    Accepts an absolute file path or a song name/keyword, the latter matched
    with the same rules the HTTP endpoint uses.
    """
    query = query.strip()
    if os.path.isfile(query):
        rel = os.path.relpath(os.path.abspath(query), music_http.MUSIC_ROOT).replace(os.sep, "/")
        return None if rel.startswith("..") else rel
    return music_http.match_track(query, "")


@mcp.tool()
def list_music1(directory: str = "") -> dict:
    """List local audio files under the music library (or a subdirectory) and set them as the current playlist."""
    prefix = directory.strip()
    if os.path.isabs(prefix):
        prefix = os.path.relpath(prefix, music_http.MUSIC_ROOT).replace(os.sep, "/")
        prefix = "" if prefix == "." else prefix
    prefix = prefix.strip("/")
    if prefix.startswith(".."):
        return {"success": False, "message": f"directory not found: {directory}"}

    tracks = [t for t in music_http.TRACKS if not prefix or t.startswith(prefix + "/")]
    if not tracks:
        return {"success": False, "message": f"no tracks found: {directory or music_http.MUSIC_ROOT}"}

    _playlist.clear()
    _playlist.extend(tracks)
    _reindex()
    logger.info("Listing %d tracks under %r", len(_playlist), prefix or music_http.MUSIC_ROOT)
    return {
        "success": True,
        "directory": _to_file(prefix).rstrip("/"),
        "count": len(_playlist),
        "files": [_to_file(t) for t in _playlist],
        "urls": [_to_url(t) for t in _playlist],
    }


@mcp.tool()
def play_music1(query: str) -> dict:
    """Play a local music track on the user's device.

    'query' is an absolute file path or a filename/keyword found under the
    music library. Returns a playable HTTP URL (field 'url') which the
    platform streams to the device. Do not read the URL aloud; just confirm
    the track name to the user.
    """
    rel = _resolve(query)
    if rel is None:
        return {"success": False, "message": f"no audio file matched: {query}"}
    return _select(rel)


@mcp.tool()
def next_music() -> dict:
    """Select the next track in the current playlist and return its playable URL."""
    if not _playlist:
        return {"success": False, "message": "playlist is empty, call list_music1 first"}
    global _index
    _index = (_index + 1) % len(_playlist)
    return _select(_playlist[_index])


@mcp.tool()
def prev_music() -> dict:
    """Select the previous track in the current playlist and return its playable URL."""
    if not _playlist:
        return {"success": False, "message": "playlist is empty, call list_music1 first"}
    global _index
    _index = (_index - 1) % len(_playlist)
    return _select(_playlist[_index])


@mcp.tool()
def get_status() -> dict:
    """Report the currently selected track, its URL and playlist position."""
    return {
        "success": True,
        "file": _to_file(_current) if _current else None,
        "track": _track_info(_current) if _current else None,
        "playlist_len": len(_playlist),
        "index": _index,
        "note": "playback itself happens on the remote device; pause/stop use the device's own controls",
    }


# Start the server
if __name__ == "__main__":
    mcp.run(transport="stdio")

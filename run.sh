#!/bin/bash
cd "$(dirname "$0")"
ROOT=$(pwd)

# 云端凭据放 .env（已 gitignore，不入库），格式见 .env.example
if [ -f "$ROOT/.env" ]; then
	set -a
	. "$ROOT/.env"
	set +a
fi
if [ -z "${MCP_ENDPOINT:-}" ]; then
	echo "MCP_ENDPOINT not set: cp .env.example .env and fill in the token" >&2
	exit 1
fi

. ../xiaozi_venv/bin/activate
PY3=$(command -v python3) || { echo "venv python3 not found"; exit 1; }

export MUSIC_ROOT=/mnt/nas/media/audio
export MUSIC_BASE_URL=https://music.covid.ccwu.cc
# 高码率源（320k mp3 与 flac/wav）统一降到该码率，原用 192k，公网卡顿后改为 128k
export MUSIC_TRANSCODE_BITRATE=128k
export MUSIC_MAX_MP3_KBPS=128

MUSIC_HTTP_DIR=services/music-http
LOG_DIR=$ROOT/logs
export MUSIC_CACHE_DIR=$ROOT/var/cache/music-http
mkdir -p "$LOG_DIR" "$MUSIC_CACHE_DIR"

PIPE_PATTERN='python3 mcp_pipe\.py'
HTTP_PATTERN='python3 music_http_server\.py'
CHILD_PATTERN='mcp_tools/music_tool\.py'

# 命令行和工作目录同时匹配才算目标进程，避免误杀同名的其它服务；僵尸进程跳过
pid_of() {
	local pid
	for pid in $(pgrep -f "$1"); do
		case "$(ps -o stat= -p "$pid" 2>/dev/null)" in Z*) continue ;; esac
		[ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null)" = "$2" ] && { echo "$pid"; return 0; }
	done
	return 1
}

wait_gone() {
	local i
	for i in $(seq 1 20); do
		kill -0 "$1" 2>/dev/null || return 0
		sleep 0.3
	done
	return 1
}

stop_one() {
	kill "$2" 2>/dev/null || return 0
	if wait_gone "$2"; then
		echo "stopped $1 (pid $2)"
	else
		kill -9 "$2" 2>/dev/null
		echo "killed $1 (pid $2)"
	fi
}

start_http() {
	local pid
	if pid=$(pid_of "$HTTP_PATTERN" "$ROOT/$MUSIC_HTTP_DIR"); then
		echo "music-http already running (pid $pid)"
		return 0
	fi
	echo "starting music-http"
	# setsid -f 双fork 彻底脱离本 shell，避免脚本退出时被 wait 卡住（管道调用时尤其明显）
	(cd "$MUSIC_HTTP_DIR" && setsid -f "$PY3" music_http_server.py >> "$LOG_DIR/music_http.log" 2>&1 < /dev/null)
	sleep 2
	if pid=$(pid_of "$HTTP_PATTERN" "$ROOT/$MUSIC_HTTP_DIR"); then
		echo "music-http started (pid $pid)"
	else
		echo "music-http failed to start"
		return 1
	fi
}

start_pipe() {
	local pid
	if pid=$(pid_of "$PIPE_PATTERN" "$ROOT"); then
		echo "mcp_pipe already running (pid $pid)"
		return 0
	fi
	echo "starting mcp_pipe"
	setsid -f "$PY3" mcp_pipe.py >> "$LOG_DIR/mcp_pipe.log" 2>&1 < /dev/null
	sleep 2
	if pid=$(pid_of "$PIPE_PATTERN" "$ROOT"); then
		echo "mcp_pipe started (pid $pid)"
	else
		echo "mcp_pipe failed to start"
		return 1
	fi
}

do_stop() {
	local pid
	# 先停网关，它退出时会带走自己拉起的 music MCP 子进程
	if pid=$(pid_of "$PIPE_PATTERN" "$ROOT"); then
		stop_one mcp_pipe "$pid"
	else
		echo "mcp_pipe not running"
	fi
	if pid=$(pid_of "$CHILD_PATTERN" "$ROOT"); then
		stop_one music-mcp "$pid"
	fi
	if pid=$(pid_of "$HTTP_PATTERN" "$ROOT/$MUSIC_HTTP_DIR"); then
		stop_one music-http "$pid"
	else
		echo "music-http not running"
	fi
}

do_status() {
	local rc=0 pid health
	if pid=$(pid_of "$HTTP_PATTERN" "$ROOT/$MUSIC_HTTP_DIR"); then
		health=$(curl -s -m 2 http://127.0.0.1:2233/health)
		printf '%-12s running  pid %-8s %s\n' music-http "$pid" "${health:-no response}"
	else
		printf '%-12s stopped\n' music-http
		rc=1
	fi
	if pid=$(pid_of "$PIPE_PATTERN" "$ROOT"); then
		printf '%-12s running  pid %s\n' mcp_pipe "$pid"
	else
		printf '%-12s stopped\n' mcp_pipe
		rc=1
	fi
	if pid=$(pid_of "$CHILD_PATTERN" "$ROOT"); then
		printf '%-12s running  pid %s\n' music-mcp "$pid"
	else
		printf '%-12s stopped\n' music-mcp
	fi
	return $rc
}

case "${1:-start}" in
	start)
		start_http
		start_pipe
		;;
	stop)
		do_stop
		;;
	restart)
		do_stop
		start_http
		start_pipe
		;;
	status)
		do_status
		;;
	*)
		echo "usage: $0 {start|stop|restart|status}"
		exit 2
		;;
esac


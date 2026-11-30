#!/usr/bin/env bash
# 快速重启 Web 双场景控制台（车联网 + 低空无人机，两个独立进程/端口）
#
# 流程：定位旧进程（pid 文件 + 端口占用，双重来源）→ TERM → 等端口释放
#      → 起新进程（road/lowalt 各一个）→ 分别探活直到 /api/config 返回 200。
#
# 用法：
#   ./sim_start.sh                         # 重启 0.0.0.0:8080 + :8081
#   ./sim_start.sh --port 8090 --lowalt-port 8091
#   ./sim_start.sh --host 127.0.0.1
#   ./sim_start.sh --scene road            # 只重启车联网
#   ./sim_start.sh --scene lowalt          # 只重启低空
#   ./sim_start.sh --status                # 只看两个场景状态
#   ./sim_start.sh --timeout 40            # 每个场景的探活等待（默认 25 s）
#
# 说明：
#   - 车联网 pid/log：out/web.pid、out/web.log；
#   - 低空 pid/log：out/web-lowalt.pid、out/web-lowalt.log；
#   - 停进程前校验命令行确实是 isacsim web，避免 PID 复用误杀；
#   - TERM 不退自动升级 KILL，并显式等待端口释放；
#   - 两个场景都探活成功才返回 0；失败时打印对应日志末尾并以非零退出。

set -uo pipefail
cd "$(dirname "$0")" || exit 1

HOST="0.0.0.0"
ROAD_PORT=8080
LOWALT_PORT=8081
SCENE="both"
STOP_TIMEOUT=8       # 发完 TERM 最多等这么久
READY_TIMEOUT=25     # 每个场景最多等这么久出 200
PY=".venv/bin/python"
STATUS_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --host)         HOST="${2:?--host 需要参数}"; shift 2 ;;
    --port)         ROAD_PORT="${2:?--port 需要参数}"; shift 2 ;;
    --lowalt-port)  LOWALT_PORT="${2:?--lowalt-port 需要参数}"; shift 2 ;;
    --scene)        SCENE="${2:?--scene 需要参数}"; shift 2 ;;
    --timeout)      READY_TIMEOUT="${2:?--timeout 需要参数}"; shift 2 ;;
    --status)       STATUS_ONLY=1; shift ;;
    -h|--help)      sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "未知参数：$1（用 --help 查看用法）" >&2; exit 2 ;;
  esac
done

case "$ROAD_PORT" in
  ''|*[!0-9]*) echo "--port 必须是数字：$ROAD_PORT" >&2; exit 2 ;;
esac
case "$LOWALT_PORT" in
  ''|*[!0-9]*) echo "--lowalt-port 必须是数字：$LOWALT_PORT" >&2; exit 2 ;;
esac
case "$SCENE" in
  both|road|lowalt) ;;
  *) echo "--scene 只能是 both/road/lowalt：$SCENE" >&2; exit 2 ;;
esac
if [ "$ROAD_PORT" = "$LOWALT_PORT" ]; then
  echo "--port 与 --lowalt-port 不能相同" >&2
  exit 2
fi

now_ms() { date +%s%3N; }
probe_host() {
  case "$HOST" in
    0.0.0.0|::|'') echo "127.0.0.1" ;;
    *)            echo "$HOST" ;;
  esac
}
PROBE_HOST=$(probe_host)

# ---------------------------------------------------------------- 进程探测
alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null && ! zombie "$1"; }

zombie() {
  local st
  [ -r "/proc/$1/stat" ] || return 1
  st=$(awk '{print $3}' "/proc/$1/stat" 2>/dev/null) || return 1
  [ "$st" = "Z" ]
}

is_isacsim_web() {
  local pid="$1" cmd
  cmd=$( { tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null ) || return 1
  case "$cmd" in
    *isacsim*web*) return 0 ;;
  esac
  return 1
}

port_open() {
  local port="$1"
  (exec 3<>"/dev/tcp/${PROBE_HOST}/${port}") >/dev/null 2>&1
}

port_pids() {
  local port="$1" pids=""
  if command -v ss >/dev/null 2>&1; then
    pids=$(ss -ltnp 2>/dev/null \
           | awk -v p=":${port}\$" '$4 ~ p' \
           | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u)
  fi
  if [ -z "$pids" ] && command -v lsof >/dev/null 2>&1; then
    pids=$(lsof -tiTCP:"${port}" -sTCP:LISTEN 2>/dev/null | sort -u)
  fi
  printf '%s\n' "$pids" | sed '/^$/d'
}

http_ok() {
  local url="$1"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -m 2 -o /dev/null "${url}/api/config" >/dev/null 2>&1
  else
    "$PY" - "${url}/api/config" >/dev/null 2>&1 <<'EOF'
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=2) as r:
    r.read(1)
EOF
  fi
}

owns_port() {
  local pid="$1" port="$2" cmd
  cmd=$( { tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null ) || return 1
  case "$cmd" in
    *"--port $port"*|*"--port=$port"*) return 0 ;;
  esac
  return 1
}

old_pids() {  # pid 文件 + 端口占用，去重；只保留“确实是本端口的 isacsim web”
  local pidfile="$1" port="$2" file_pid=""
  [ -f "$pidfile" ] && file_pid=$(tr -dc '0-9' < "$pidfile")
  {
    [ -n "$file_pid" ] && echo "$file_pid"
    port_pids "$port"
  } | sort -u | while read -r pid; do
    [ -n "$pid" ] || continue
    alive "$pid" || continue
    is_isacsim_web "$pid" || continue
    if owns_port "$pid" "$port" || port_pids "$port" | grep -qx "$pid"; then
      echo "$pid"
    fi
  done
}

status_one() {
  local label="$1" port="$2" pidfile="$3"
  local url="http://${PROBE_HOST}:${port}" file_pid owners
  echo "【${label}】${url}"
  file_pid=$(cat "$pidfile" 2>/dev/null || true)
  if [ -z "$file_pid" ]; then
    echo "  pid 文件：${pidfile} → (不存在)"
  elif alive "$file_pid" && is_isacsim_web "$file_pid"; then
    echo "  pid 文件：${pidfile} → ${file_pid}（存活）"
  else
    echo "  pid 文件：${pidfile} → ${file_pid}（已失效）"
  fi
  owners=$(port_pids "$port" | tr '\n' ' ')
  if [ -n "${owners// /}" ]; then
    echo "  监听进程：${owners}"
  else
    echo "  监听进程：(端口未监听，或属于其他用户)"
  fi
  if http_ok "$url"; then
    echo "  探活    ：OK"
    return 0
  fi
  echo "  探活    ：失败（未起来，或进程在但接口不应答）"
  return 1
}

stop_one() {
  local label="$1" port="$2" pidfile="$3"
  local pids left deadline pid
  pids=$(old_pids "$pidfile" "$port" | tr '\n' ' ')
  pids=${pids% }

  if [ -n "$pids" ]; then
    echo "→ ${label} 停止旧进程：${pids}"
    for pid in $pids; do
      kill -TERM "$pid" 2>/dev/null || true
    done
    deadline=$(( $(now_ms) + STOP_TIMEOUT * 1000 ))
    while [ "$(now_ms)" -lt "$deadline" ]; do
      left=""
      for pid in $pids; do alive "$pid" && left="$left $pid"; done
      [ -z "${left// /}" ] && break
      sleep 0.1
    done
    for pid in $pids; do
      if alive "$pid"; then
        echo "→ ${label} ${pid} 未响应 TERM，强制结束"
        kill -KILL "$pid" 2>/dev/null || true
      fi
    done
    sleep 0.2
  elif port_open "$port"; then
    echo "端口 ${port} 被占用，但看不到可识别的 isacsim web 进程。" >&2
    echo "可能属于其他用户；请手动处理（例如 sudo ss -ltnp | grep :${port}）后重试。" >&2
    return 1
  fi

  deadline=$(( $(now_ms) + 3000 ))
  while port_open "$port" && [ "$(now_ms)" -lt "$deadline" ]; do sleep 0.05; done
  if port_open "$port"; then
    echo "端口 ${port} 仍未释放，放弃启动。" >&2
    return 1
  fi
  return 0
}

start_one() {
  local label="$1" scene="$2" port="$3" peer="$4" pidfile="$5" log="$6"
  local url="http://${PROBE_HOST}:${port}" new_pid offset deadline ready=0

  mkdir -p "$(dirname "$log")" "$(dirname "$pidfile")"
  if [ -f "$log" ] && [ "$(stat -c %s "$log" 2>/dev/null || echo 0)" -gt 5242880 ]; then
    mv -f "$log" "${log}.1"
  fi
  printf '\n===== %s  restart %s:%s (%s) =====\n' \
    "$(date '+%F %T')" "$HOST" "$port" "$label" >> "$log"
  offset=$(( $(stat -c %s "$log" 2>/dev/null || echo 0) + 1 ))

  nohup "$PY" -m isacsim web --host "$HOST" --port "$port" \
    --scene "$scene" --peer-port "$peer" >> "$log" 2>&1 &
  new_pid=$!
  echo "$new_pid" > "$pidfile"

  deadline=$(( $(now_ms) + READY_TIMEOUT * 1000 ))
  while [ "$(now_ms)" -lt "$deadline" ]; do
    if ! alive "$new_pid"; then
      break
    fi
    if http_ok "$url"; then
      ready=1
      break
    fi
    sleep 0.15
  done

  if [ "$ready" -ne 1 ]; then
    echo "✗ ${label} 启动失败（pid ${new_pid}，端口 ${port}）。本次输出：${log}" >&2
    tail -c +"${offset}" "$log" 2>/dev/null | tail -n 30 >&2
    rm -f "$pidfile"
    return 1
  fi
  echo "✓ ${label} 已就绪 ${url}  (pid ${new_pid}，日志 ${log})"
  return 0
}

# ---------------------------------------------------------------- 状态查看
if [ "$STATUS_ONLY" -eq 1 ]; then
  overall=0
  case "$SCENE" in
    both)
      status_one "车联网" "$ROAD_PORT" "out/web.pid" || overall=1
      status_one "低空无人机" "$LOWALT_PORT" "out/web-lowalt.pid" || overall=1
      ;;
    road)
      status_one "车联网" "$ROAD_PORT" "out/web.pid" || overall=1
      ;;
    lowalt)
      status_one "低空无人机" "$LOWALT_PORT" "out/web-lowalt.pid" || overall=1
      ;;
  esac
  exit "$overall"
fi

# ---------------------------------------------------------------- 重启
[ -x "$PY" ] || { echo "找不到解释器：$PY（请在项目根目录运行）" >&2; exit 1; }
mkdir -p "out"

START_MS=$(now_ms)

# 先全部停掉，避免“旧的 road 还占着 8080”影响新进程。
case "$SCENE" in
  both)
    stop_one "车联网" "$ROAD_PORT" "out/web.pid" || exit 1
    stop_one "低空无人机" "$LOWALT_PORT" "out/web-lowalt.pid" || exit 1
    ;;
  road)
    stop_one "车联网" "$ROAD_PORT" "out/web.pid" || exit 1
    ;;
  lowalt)
    stop_one "低空无人机" "$LOWALT_PORT" "out/web-lowalt.pid" || exit 1
    ;;
esac

# 再启动；任一失败则回滚本次已启动的进程，避免半套服务。
started=""
start_road() {
  start_one "车联网" "road" "$ROAD_PORT" "$LOWALT_PORT" \
    "out/web.pid" "out/web.log" || return 1
  started="$started road"
}
start_lowalt() {
  start_one "低空无人机" "lowalt" "$LOWALT_PORT" "$ROAD_PORT" \
    "out/web-lowalt.pid" "out/web-lowalt.log" || return 1
  started="$started lowalt"
}

if ! { case "$SCENE" in
         both) start_road && start_lowalt ;;
         road) start_road ;;
         lowalt) start_lowalt ;;
       esac; }; then
  for item in $started; do
    case "$item" in
      road) stop_one "车联网" "$ROAD_PORT" "out/web.pid" >/dev/null 2>&1 || true ;;
      lowalt) stop_one "低空无人机" "$LOWALT_PORT" "out/web-lowalt.pid" >/dev/null 2>&1 || true ;;
    esac
  done
  exit 1
fi

ELAPSED=$(( $(now_ms) - START_MS ))
if [ "$SCENE" = "both" ]; then
  echo "✓ 双场景控制台已就绪：车联网 http://${PROBE_HOST}:${ROAD_PORT} · 低空无人机 http://${PROBE_HOST}:${LOWALT_PORT}（用时 ${ELAPSED} ms）"
else
  echo "✓ 控制台已就绪（用时 ${ELAPSED} ms）"
fi

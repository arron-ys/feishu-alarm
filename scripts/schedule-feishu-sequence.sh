#!/bin/zsh
# 在指定时间执行一次固定动作。
# 用法：
#   ./scripts/schedule-feishu-sequence.sh 18:32
#   ./scripts/schedule-feishu-sequence.sh 09:00 --wait 30

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_TIME="${1:-}"
shift || true

if [[ -z "$TARGET_TIME" ]]; then
  echo "用法: $0 HH:MM [--wait 秒数]" >&2
  exit 2
fi

if [[ ! "$TARGET_TIME" =~ '^[0-9][0-9]:[0-9][0-9]$' ]]; then
  echo "时间格式必须是 HH:MM，例如 18:32" >&2
  exit 2
fi

WAIT_SECONDS=30
if [[ "${1:-}" == "--wait" ]]; then
  WAIT_SECONDS="${2:-}"
fi

RUN_SCRIPT="$ROOT/scripts/feishu-sequence.sh"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

TARGET_EPOCH="$(date -j -f '%Y-%m-%d %H:%M:%S' "$(date '+%Y-%m-%d') ${TARGET_TIME}:00" '+%s')"
NOW_EPOCH="$(date '+%s')"

if (( TARGET_EPOCH <= NOW_EPOCH )); then
  echo "今天的 $TARGET_TIME 已经过了。请改一个稍后的时间。" >&2
  exit 1
fi

DELAY=$(( TARGET_EPOCH - NOW_EPOCH ))
LABEL="com.connecthuawei.feishu.sequence"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
JOB_LOG="$LOG_DIR/schedule-${TARGET_TIME//:/}-$(date '+%Y%m%d-%H%M%S').log"
UID_NUM="$(id -u)"

mkdir -p "$HOME/Library/LaunchAgents"

# 先卸掉旧任务，避免重复执行。
launchctl bootout "gui/${UID_NUM}/${LABEL}" >/dev/null 2>&1 || true

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>/bin/zsh</string>
    <string>-c</string>
    <string>sleep ${DELAY}; "${RUN_SCRIPT}" --wait ${WAIT_SECONDS}; exit_code=\$?; launchctl bootout gui/${UID_NUM}/${LABEL} >/dev/null 2>&amp;1 || true; exit \$exit_code</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${JOB_LOG}</string>
  <key>StandardErrorPath</key>
  <string>${JOB_LOG}</string>
</dict>
</plist>
EOF

launchctl bootstrap "gui/${UID_NUM}" "$PLIST"

echo "已安排: 今天 $TARGET_TIME 执行固定动作"
echo "调度日志: $JOB_LOG"
echo "到点后请不要拔掉 USB，并保持 Mac 醒着。"
echo "这个定时任务由系统托管，关掉聊天窗口也不会取消。"

#!/bin/zsh
# 固定动作：解锁/亮屏 -> 打开飞书 -> 等待 -> 关闭飞书 -> 锁屏/熄屏
# 用法：
#   ./scripts/feishu-sequence.sh
#   ./scripts/feishu-sequence.sh --wait 30
#   ./scripts/feishu-sequence.sh --wait 30 --debug-shots --alarm-name 早上闹钟

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WAIT_SECONDS=30
DEBUG_SHOTS=0
SEND_MAIL=0
REPORT_VERIFICATION=0
VERIFICATION_EXIT=0
ALARM_NAME="闹钟"
PACKAGE="com.ss.android.lark"
ACTIVITY="com.ss.android.lark/.main.app.MainActivity"
LOG_DIR="$ROOT/logs"
STRUCTURED="${FEISHU_STRUCTURED_LOG:-0}"
RUN_ID="${FEISHU_RUN_ID:-}"
if [[ "$STRUCTURED" != 1 ]]; then
  mkdir -p "$LOG_DIR"
  STAMP="$(date '+%Y%m%d-%H%M%S')"
  LOG_FILE="$LOG_DIR/feishu-sequence-$STAMP.log"
fi
STEP="device"
SHOT_STAMP=""
FEISHU_OPENED_AT=0
SHOT_FILE_2=""
SHOT_FILE_29=""
MAIL_TO=""
if [[ "$STRUCTURED" != 1 && -f "$ROOT/data/settings.json" ]]; then
  MAIL_TO="$(/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 - "$ROOT/data/settings.json" <<'PY'
import json
import sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    print(str(json.loads(p.read_text()).get("email_to") or "").strip())
except (OSError, ValueError, AttributeError):
    print("")
PY
)"
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --wait)
      WAIT_SECONDS="$2"
      shift 2
      ;;
    --debug-shots)
      DEBUG_SHOTS=1
      shift
      ;;
    --send-mail)
      SEND_MAIL=1
      shift
      ;;
    --report-verification)
      REPORT_VERIFICATION=1
      shift
      ;;
    --mail-to)
      MAIL_TO="$2"
      shift 2
      ;;
    --alarm-name)
      ALARM_NAME="$2"
      shift 2
      ;;
    *)
      echo "未知参数: $1" >&2
      exit 2
      ;;
  esac
done

find_adb() {
  local candidates=(
    "$ROOT/tools/platform-tools/adb"
    "$HOME/Library/Android/sdk/platform-tools/adb"
    "/opt/homebrew/bin/adb"
    "/usr/local/bin/adb"
  )
  local candidate
  for candidate in "${candidates[@]}"; do
    if [[ -x "$candidate" ]]; then
      echo "$candidate"
      return 0
    fi
  done
  if command -v adb >/dev/null 2>&1; then
    command -v adb
    return 0
  fi
  return 1
}

log() {
  [[ "$STRUCTURED" != 1 ]] || return 0
  local line
  line="$(date '+%Y-%m-%d %H:%M:%S') $*"
  print -r -- "$line" | tee -a "$LOG_FILE"
}

event() {
  [[ "$STRUCTURED" == 1 ]] || return 0
  local step="$1" outcome="$2" code="${3:-}" observed="${4:-}" expected="${5:-}" rc="${6:-}"
  observed="${observed//$'\n'/ }"
  observed="${observed//$'\r'/ }"
  observed="${observed//$'\t'/ }"
  printf 'FEISHU_EVENT\t%s\t%s\t%s\t%s\t%s\t%s\n' "$step" "$outcome" "$code" "$rc" "$expected" "${observed[1,600]}"
}

begin_step() {
  STEP="$1"
  event "$STEP" started
}

fail() {
  event "$STEP" failed "$1" "$2" "${3:-}" "${4:-}"
  log "失败: $2"
  exit 1
}

adb_cmd() {
  "$ADB" "$@"
}

adb_failure_code() {
  local message="${(L)1}"
  case "$message" in
    *unauthorized*) print unauthorized ;;
    *offline*) print offline ;;
    *'more than one device'*) print multiple_devices ;;
    *'no devices'*|*'device disconnected'*|*device*'not found'*|*'closed'*) print disconnected ;;
    *) print adb_command ;;
  esac
}

adb_action() {
  local output rc
  if output="$(adb_cmd "$@" 2>&1)"; then
    return 0
  else
    rc=$?
    fail "$(adb_failure_code "$output")" "ADB ${1} ${2:-} ${3:-} 返回 ${rc}。${output}" "ADB 命令成功" "$rc"
  fi
}

check_device() {
  local listing rc states
  begin_step device
  ADB="$(find_adb)" || fail adb_missing "找不到 ADB。" "ADB 可执行"
  if listing="$(adb_cmd devices 2>&1)"; then
    states="$(print -r -- "$listing" | awk '$2=="device" || $2=="offline" || $2=="unauthorized" {print $2}')"
  else
    rc=$?
    fail adb_query "读取 ADB 设备失败。$listing" "ADB 返回设备状态" "$rc"
  fi
  case "$states" in
    device) event "$STEP" ok "" "ADB 状态 device" ;;
    unauthorized) fail unauthorized "ADB 状态 unauthorized。" "一台已授权设备" ;;
    offline) fail offline "ADB 状态 offline。" "一台在线设备" ;;
    '') fail disconnected "ADB 未列出设备。" "一台在线设备" ;;
    *) fail multiple_devices "ADB 列出多台设备，无法确定此次目标。" "一台在线设备" ;;
  esac
}

window_value() {
  awk -v key="$1" '$0 ~ key {
    if (key == "mCurrentFocus=" && $0 ~ /Emui:ProximityWnd/) print "Emui:ProximityWnd";
    else if (match($0, /[[:alnum:]_.]+\/[[:alnum:]_.$]+/)) print substr($0, RSTART, RLENGTH);
    exit;
  }'
}

wakefulness() {
  adb_cmd shell dumpsys power | awk -F= '/mWakefulness=/{if (!found++) print $2}'
}

keyguard_showing() {
  adb_cmd shell dumpsys window policy | awk '/showing=/{if (!found++) print $1}'
}

unlock_screen() {
  begin_step wake
  log "步骤1: 亮屏并尝试解开屏锁"
  adb_action shell input keyevent KEYCODE_WAKEUP
  sleep 1
  adb_cmd shell wm dismiss-keyguard >/dev/null 2>&1 || true
  sleep 0.5

  local showing wake
  showing="$(keyguard_showing || true)"
  wake="$(wakefulness || true)"

  # 只有系统仍显示锁屏时才上滑。当前这台无密码手机，亮屏后通常已直接进入桌面。
  if [[ "$showing" == "showing=true" ]]; then
    log "检测到锁屏仍在显示，执行上滑"
    adb_action shell input swipe 612 2200 612 700 300
    sleep 1
  fi

  adb_action shell input keyevent KEYCODE_HOME
  sleep 0.5
  event "$STEP" ok "" "唤醒=${wake:-未知}，锁屏=${showing:-未知}；已发送 Home。"
  log "唤醒=${wake:-未知}，锁屏=${showing:-未知}；已发送 Home。"
}

sanitize_alarm_name() {
  local name="$1"
  name="${name//\//_}"
  name="${name//\\/_}"
  name="${name//:/_}"
  name="${name//\*/_}"
  name="${name//\?/_}"
  name="${name//\"/_}"
  name="${name//</_}"
  name="${name//>/_}"
  name="${name//|/_}"
  if [[ -z "$name" ]]; then
    name="闹钟"
  fi
  echo "$name"
}

capture_debug_shot() {
  local suffix="$1" step="$2"
  local folder safe_name file temporary size tries error rc signature
  begin_step "$step"
  if [[ -z "$SHOT_STAMP" ]]; then
    SHOT_STAMP="$(date '+%H%M%S')"
    if [[ -n "$RUN_ID" ]]; then
      SHOT_STAMP="${SHOT_STAMP}_${RUN_ID[-8,-1]}"
    fi
  fi
  folder="$ROOT/screen_shot/$(date '+%m月%d日')"
  if error="$(mkdir -p "$folder" 2>&1)"; then
    :
  else
    rc=$?
    event "$STEP" failed shot_write "创建截图目录失败。$error" "截图目录可写" "$rc"
    return 1
  fi
  safe_name="$(sanitize_alarm_name "$ALARM_NAME")" || return 1
  file="$folder/${safe_name}_${SHOT_STAMP}_${suffix}.png"
  if temporary="$(mktemp "$folder/.capture.XXXXXXXX" 2>&1)"; then
    :
  else
    rc=$?
    event "$STEP" failed shot_write "创建临时截图失败。$temporary" "截图目录可写" "$rc"
    return 1
  fi

  tries=0
  while true; do
    if error="$(adb_cmd exec-out screencap -p 2>&1 > "$temporary")"; then
      size="$(wc -c < "$temporary")"
    else
      rc=$?
      local code="$(adb_failure_code "$error")"
      [[ "$code" != adb_command ]] || code=shot_capture
      event "$STEP" failed "$code" "ADB 截图失败。$error" "ADB 返回 PNG" "$rc"
      rm -f -- "$temporary"
      return 1
    fi
    # 飞书刚打开时可能还是白屏，文件会很小。等到界面真正出来再保留。
    if (( size >= 80000 )) || (( tries >= 8 )); then
      break
    fi
    tries=$(( tries + 1 ))
    sleep 1
  done
  signature="$(od -An -v -tx1 -N8 "$temporary" | tr -d ' \n')"
  if [[ "$signature" != 89504e470d0a1a0a ]]; then
    event "$STEP" failed shot_invalid "ADB 返回 ${size// /} 字节，缺少 PNG 文件头。" "ADB 返回 PNG 文件头"
    rm -f -- "$temporary"
    return 1
  fi
  if error="$(mv -- "$temporary" "$file" 2>&1)"; then
    :
  else
    rc=$?
    event "$STEP" failed shot_write "保存截图失败。$error" "截图可写入目标文件" "$rc"
    rm -f -- "$temporary"
    return 1
  fi
  event "$STEP" ok "" "${file#"$ROOT/"}，${size// /} 字节，尝试 $(( tries + 1 )) 次。"
  log "调试截图已保存: $file"
  if [[ "$suffix" == "2秒" ]]; then
    SHOT_FILE_2="$file"
  elif [[ "$suffix" == "29秒" ]]; then
    SHOT_FILE_29="$file"
  fi
}

send_debug_shots() {
  if [[ -z "$SHOT_FILE_2" || -z "$SHOT_FILE_29" ]]; then
    log "截图不完整，跳过发邮件"
    event mail skipped "" "两张截图未完整保存。"
    return 0
  fi
  begin_step mail
  if [[ -z "${MAIL_TO//[[:space:]]/}" ]]; then
    event mail failed mail_recipient_missing "未填写收件邮箱，没有发送验证邮件。" "已填写收件邮箱"
    log "未填写收件邮箱，没有发送验证邮件。"
    return 1
  fi
  local subject output rc
  subject="飞书闹钟截图 ${ALARM_NAME} ${SHOT_STAMP}"
  if output="$("$ROOT/scripts/send-screenshots-mail.sh" "$MAIL_TO" "$subject" "$SHOT_FILE_2" "$SHOT_FILE_29" 2>&1)"; then
    log "已提交给 Mail，收件未确认。"
    event "$STEP" submitted "" "已提交给 Mail，收件未确认。" "Mail 接受提交" 0
  else
    rc=$?
    event "$STEP" failed mail_submit "Mail 提交失败。$output" "Mail 接受提交" "$rc"
    log "Mail 提交失败，检查 Mac Mail 设置及自动化权限。"
    return 1
  fi
}

wait_after_feishu_open() {
  local now elapsed second_shot_at
  event wait started

  if (( DEBUG_SHOTS == 1 || SEND_MAIL == 1 )); then
    now="$(date '+%s')"
    elapsed=$(( now - FEISHU_OPENED_AT ))
    if (( elapsed < 2 )); then
      sleep $(( 2 - elapsed ))
    fi
    if ! capture_debug_shot "2秒" shot_early; then
      log "截图失败: 2秒"
      VERIFICATION_EXIT=10
    fi
    second_shot_at=29
    if (( WAIT_SECONDS < 29 )); then
      second_shot_at=$WAIT_SECONDS
    fi
    now="$(date '+%s')"
    elapsed=$(( now - FEISHU_OPENED_AT ))
    if (( elapsed < second_shot_at )); then
      sleep $(( second_shot_at - elapsed ))
    fi
    if ! capture_debug_shot "29秒" shot_late; then
      log "截图失败: 29秒"
      VERIFICATION_EXIT=10
    fi
    if (( SEND_MAIL == 1 )); then
      if ! send_debug_shots; then
        VERIFICATION_EXIT=11
      fi
    else
      log "邮件验证已关闭，本次不发邮件"
      event mail skipped "" "邮件验证已关闭。"
    fi
    now="$(date '+%s')"
    elapsed=$(( now - FEISHU_OPENED_AT ))
    if (( elapsed < WAIT_SECONDS )); then
      log "步骤3: 继续等待到 ${WAIT_SECONDS} 秒"
      sleep $(( WAIT_SECONDS - elapsed ))
    else
      log "步骤3: 等待时间已到"
    fi
  else
    event shot_early skipped "" "调试和邮件验证均已关闭。"
    event shot_late skipped "" "调试和邮件验证均已关闭。"
    event mail skipped "" "邮件验证已关闭。"
    log "步骤3: 等待 ${WAIT_SECONDS} 秒"
    sleep "$WAIT_SECONDS"
  fi
  event wait ok "" "停留时间已到。"
}

open_feishu() {
  begin_step open
  log "步骤2: 打开飞书"
  local output rc windows focus focused pid evidence
  if output="$(adb_cmd shell am start -n "$ACTIVITY" 2>&1)"; then
    if [[ "$output" == *'Error:'* || "$output" == *'Error type '* ]]; then
      fail launch_app "打开飞书指令返回错误。$output" "飞书 Activity 可以启动" 0
    fi
  else
    rc=$?
    local code="$(adb_failure_code "$output")"
    [[ "$code" != adb_command ]] || code=launch_app
    fail "$code" "打开飞书指令失败。$output" "飞书 Activity 可以启动" "$rc"
  fi
  FEISHU_OPENED_AT="$(date '+%s')"
  sleep 2
  if windows="$(adb_cmd shell dumpsys window 2>&1)"; then
    focus="$(print -r -- "$windows" | window_value mCurrentFocus=)"
    focused="$(print -r -- "$windows" | window_value 'mFocusedApp=|mCurrentApp=')"
  else
    rc=$?
    fail "$(adb_failure_code "$windows")" "打开指令返回 0；读取焦点失败。$windows" "可以查询焦点" "$rc"
  fi
  evidence="打开指令返回 0；焦点=${focus:-未知}；当前 Activity=${focused:-未知}。"
  log "打开后前台: $focus"
  if [[ "$focus" != "$PACKAGE/"* ]]; then
    if pid="$(adb_cmd shell pidof "$PACKAGE" 2>/dev/null)" && [[ -n "$pid" ]]; then
      evidence+=" 已查到飞书进程。"
    else
      evidence+=" 飞书进程未确认。"
    fi
    if [[ "$focus" == 'Emui:ProximityWnd' ]]; then
      fail proximity "$evidence" "飞书窗口取得焦点"
    fi
    fail foreground "$evidence" "飞书窗口取得焦点"
  fi
  event "$STEP" ok "" "$evidence" "飞书窗口取得焦点" 0
}

close_feishu() {
  begin_step close
  log "步骤4: 关闭飞书"
  adb_action shell am force-stop "$PACKAGE"
  sleep 1
  adb_action shell input keyevent KEYCODE_HOME
  sleep 0.5
  local pid rc
  if pid="$(adb_cmd shell pidof "$PACKAGE" 2>&1)"; then
    [[ -z "$pid" ]] || fail app_running "已发出关闭命令，飞书进程仍在运行。" "飞书进程已退出"
  else
    rc=$?
    if [[ -n "$pid" ]] || (( rc != 1 )); then
      fail "$(adb_failure_code "$pid")" "关闭命令已执行，未能确认进程退出。$pid" "飞书进程已退出" "$rc"
    fi
  fi
  event "$STEP" ok "" "已确认飞书进程退出，并发送 Home。"
  log "已确认飞书进程退出，并发送 Home。"
}

lock_screen() {
  begin_step screen
  log "步骤5: 锁屏/熄屏"
  adb_action shell input keyevent KEYCODE_SLEEP
  sleep 1
  local state rc
  if state="$(wakefulness 2>&1)"; then
    [[ "$state" == "Dozing" || "$state" == "Asleep" ]] || fail screen_awake "唤醒状态=${state:-未知}。" "Dozing 或 Asleep"
  else
    rc=$?
    fail "$(adb_failure_code "$state")" "读取唤醒状态失败。$state" "可读取唤醒状态" "$rc"
  fi
  event "$STEP" ok "" "唤醒状态=$state。" "Dozing 或 Asleep"
  log "熄屏后唤醒状态: $state"
}

{
  log "开始执行固定动作"
  check_device
  log "使用 ADB: $ADB"
  log "等待秒数: $WAIT_SECONDS"

  log "手机已连接并授权"

  unlock_screen
  open_feishu
  wait_after_feishu_open
  close_feishu
  lock_screen
  log "全部步骤完成"
  # App callers distinguish verification errors from a failure of the phone actions.
  if (( REPORT_VERIFICATION )); then
    exit "$VERIFICATION_EXIT"
  fi
  if (( VERIFICATION_EXIT != 0 )); then
    exit 1
  fi
}

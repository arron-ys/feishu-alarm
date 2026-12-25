#!/bin/zsh
# 固定动作：解锁/亮屏 -> 打开飞书 -> 等待 -> 关闭飞书 -> 锁屏/熄屏
# 用法：
#   ./scripts/feishu-sequence.sh
#   ./scripts/feishu-sequence.sh --wait 30
#   ./scripts/feishu-sequence.sh --wait 30 --debug-shots --alarm-name 早上闹钟

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WAIT_SECONDS=30
FIRST_SHOT_OFFSET=4
MIN_FIRST_SHOT_WINDOW=3
LATE_SHOT_WINDOW=5
OPENED_EVIDENCE_WINDOW=3
DEBUG_SHOTS=0
LEGACY_MAIL=0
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
typeset -F SECONDS FEISHU_OPENED_AT=0
PYTHON="${FEISHU_PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  PYTHON="$(command -v python3)" || exit 2
fi
if [[ "$RUN_ID" =~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-f0-9]{32}$' ]]; then
  SHOT_KEY="$RUN_ID"
  SHOT_DIR="$LOG_DIR/runs/${RUN_ID[1,10]}/$RUN_ID/screenshots"
else
  SHOT_KEY="${STAMP:-$(date '+%Y%m%d-%H%M%S')}-$$"
  SHOT_DIR="$LOG_DIR/standalone/$SHOT_KEY/screenshots"
fi
EVIDENCE_FALLBACK="$ROOT/screen_shot/现场/$SHOT_KEY"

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
      # An already-running old scheduler may still pass this option. Complete
      # the phone task but never submit from inside the phone lock.
      LEGACY_MAIL=1
      DEBUG_SHOTS=1
      shift
      ;;
    --mail-to)
      shift 2
      ;;
    --report-verification)
      REPORT_VERIFICATION=1
      shift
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
if [[ ! "$WAIT_SECONDS" =~ '^[1-9][0-9]{0,3}$' ]]; then
  print -u2 -- '等待时间必须为正整数秒。'
  exit 2
fi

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
  printf 'FEISHU_EVENT\t%s\t%s\t%s\t%s\t%s\t%s\n' "$step" "$outcome" "$code" "$rc" "$expected" "${observed[1,600]}" || true
}

begin_step() {
  STEP="$1"
  event "$STEP" started
}

fail() {
  event "$STEP" failed "$1" "$2" "${3:-}" "${4:-}"
  log "失败: $2"
  return 1
}

adb_cmd() {
  adb_bounded -s "$ADB_SERIAL" "$@"
}

adb_bounded() {
  "$PYTHON" -Bc 'import subprocess, sys
try:
    sys.exit(subprocess.run(sys.argv[1:], timeout=5).returncode)
except subprocess.TimeoutExpired:
    print("ADB timed out", file=sys.stderr)
    sys.exit(124)' "$ADB" "$@"
}

adb_failure_code() {
  local message="${(L)1}"
  case "$message" in
    *'timed out'*) print adb_timeout ;;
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
  local listing rc devices states
  begin_step device
  ADB="$(find_adb)" || { fail adb_missing "找不到 ADB。" "ADB 可执行"; return 1; }
  if listing="$(adb_bounded devices 2>&1)"; then
    devices="$(print -r -- "$listing" | awk '$2=="device" || $2=="offline" || $2=="unauthorized" {print $1, $2}')"
    states="$(print -r -- "$devices" | awk '{print $2}')"
  else
    rc=$?
    fail adb_query "读取 ADB 设备失败。$listing" "ADB 返回设备状态" "$rc"
    return 1
  fi
  case "$states" in
    device)
      ADB_SERIAL="${devices%% *}"
      if [[ "${FEISHU_PIN_TARGET:-0}" == 1 ]]; then
        printf 'FEISHU_TARGET\t%s\n' "$ADB_SERIAL"
      fi
      event "$STEP" ok "" "ADB 状态 device；本次固定使用该设备。" ;;
    unauthorized) fail unauthorized "ADB 状态 unauthorized。" "一台已授权设备" ;;
    offline) fail offline "ADB 状态 offline。" "一台在线设备" ;;
    '') fail disconnected "ADB 未列出设备。" "一台在线设备" ;;
    *) fail multiple_devices "ADB 列出多台设备，无法确定此次目标。" "一台在线设备" ;;
  esac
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
  local showing wake
  wake="$(wakefulness || true)"
  if [[ "$wake" != Awake ]]; then
    adb_cmd shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1 || true
    sleep 1
    if [[ "$(wakefulness || true)" != Awake ]]; then
      event wake progress wake_retry "未确认亮屏，再尝试一次。"
      adb_action shell input keyevent KEYCODE_WAKEUP || return 1
      sleep 1
    fi
  fi
  showing="$(keyguard_showing || true)"
  if [[ "$showing" == "showing=true" ]]; then
    adb_cmd shell wm dismiss-keyguard >/dev/null 2>&1 || true
    sleep 0.5
    showing="$(keyguard_showing || true)"
    if [[ "$showing" == "showing=true" ]] && [[ "$(adb_cmd shell dumpsys window policy | awk '/secure=/{if (!found++) print $1}' || true)" == "secure=false" ]]; then
      adb_action shell input swipe 612 2200 612 700 300 || return 1
      sleep 1
      showing="$(keyguard_showing || true)"
    fi
  fi
  if [[ "$showing" == "showing=true" ]]; then
    fail keyguard "亮屏后仍显示锁屏。" "手机已解锁"
    return 1
  fi
  wake="$(wakefulness || true)"
  if [[ "$wake" != Awake ]]; then
    fail screen_not_awake "未能确认手机已亮屏：${wake:-未知}。" "Awake"
    return 1
  fi
  event "$STEP" ok "" "唤醒=${wake:-未知}，锁屏=${showing:-未知}。"
  log "唤醒=${wake:-未知}，锁屏=${showing:-未知}。"
}

foreground_helper() {
  local mode="$1"
  shift
  "$PYTHON" -B "$ROOT/scripts/feishu-foreground.py" "$mode" "$ADB" "$ADB_SERIAL" \
    "$ACTIVITY" "$SHOT_DIR" "$EVIDENCE_FALLBACK" "$@"
}

sleep_until() {
  local -F delay=$(( $1 - SECONDS ))
  if (( delay > 0 )); then
    sleep "$delay"
  fi
}

capture_at() {
  local step="$1"
  local -F cutoff="$2" budget
  budget=$(( cutoff - SECONDS - 0.08 ))
  if (( budget <= 0 )); then
    event "$step" failed shot_window "设备已到收尾时间，没有足够时间完成这张验证截图。"
    return 1
  fi
  foreground_helper verify "$step" "$budget"
}

wait_after_feishu_open() {
  local -F finish_at=$(( FEISHU_OPENED_AT + WAIT_SECONDS ))
  local -F early_at=$(( FEISHU_OPENED_AT + FIRST_SHOT_OFFSET ))
  local -F late_at=$(( finish_at - LATE_SHOT_WINDOW ))
  local -F evidence_cutoff="$finish_at" evidence_budget
  event wait started
  if (( DEBUG_SHOTS == 1 && early_at < evidence_cutoff )); then
    evidence_cutoff="$early_at"
  fi
  # Leave room for starting the next stage and decoding/storing the evidence.
  evidence_budget=$(( evidence_cutoff - SECONDS - 0.35 ))
  if (( evidence_budget > OPENED_EVIDENCE_WINDOW )); then
    evidence_budget="$OPENED_EVIDENCE_WINDOW"
  fi
  if (( evidence_budget > 0 )); then
    foreground_helper evidence evidence_opened "$evidence_budget" || true
  else
    event evidence_opened skipped shot_window "没有余量保留打开后的现场图，不推迟下一步。"
  fi
  if (( DEBUG_SHOTS == 1 )); then
    if (( WAIT_SECONDS <= FIRST_SHOT_OFFSET )); then
      event shot_early failed shot_window "第 4 秒已到收尾时间，无法拍摄验证截图。"
      event shot_late skipped "" "停留时间不足；现场截图不受影响。"
      VERIFICATION_EXIT=10
    elif (( WAIT_SECONDS < FIRST_SHOT_OFFSET + MIN_FIRST_SHOT_WINDOW + LATE_SHOT_WINDOW )); then
      sleep_until "$early_at"
      capture_at shot_early "$finish_at" || true
      event shot_late failed shot_window "停留时间不足以给两张验证图各自留出拍摄时段，未拍摄第二张。"
      VERIFICATION_EXIT=10
    else
      sleep_until "$early_at"
      capture_at shot_early "$late_at" || VERIFICATION_EXIT=10
      sleep_until "$late_at"
      capture_at shot_late "$finish_at" || VERIFICATION_EXIT=10
    fi
  else
    event shot_early skipped "" "调试和执行报告均已关闭。"
    event shot_late skipped "" "调试和执行报告均已关闭。"
  fi
  sleep_until "$finish_at"
  event wait ok "" "停留时间已到。"
}

open_feishu() {
  begin_step open
  log "步骤2: 打开飞书"
  foreground_helper open || return 1
  FEISHU_OPENED_AT="$SECONDS"
}

close_feishu() {
  begin_step close
  log "步骤4: 关闭飞书"
  adb_action shell am force-stop "$PACKAGE" || return 1
  sleep 1
  # Do not inject Home into a system dialog during failure recovery.
  if [[ "$1" == normal ]]; then
    adb_action shell input keyevent KEYCODE_HOME || return 1
  fi
  sleep 0.5
  local pid rc
  if pid="$(adb_cmd shell pidof "$PACKAGE" 2>&1)"; then
    [[ -z "$pid" ]] || { fail app_running "已发出关闭命令，飞书进程仍在运行。" "飞书进程已退出"; return 1; }
  else
    rc=$?
    if [[ -n "$pid" ]] || (( rc != 1 )); then
      fail "$(adb_failure_code "$pid")" "关闭命令已执行，未能确认进程退出。$pid" "飞书进程已退出" "$rc"
      return 1
    fi
  fi
  event "$STEP" ok "" "已确认飞书进程退出。"
  log "已确认飞书进程退出。"
}

lock_screen() {
  begin_step screen
  log "步骤5: 锁屏/熄屏"
  adb_action shell input keyevent KEYCODE_SLEEP || return 1
  sleep 1
  local state rc
  if state="$(wakefulness 2>&1)"; then
    [[ "$state" == "Dozing" || "$state" == "Asleep" ]] || { fail screen_awake "唤醒状态=${state:-未知}。" "Dozing 或 Asleep"; return 1; }
  else
    rc=$?
    fail "$(adb_failure_code "$state")" "读取唤醒状态失败。$state" "可读取唤醒状态" "$rc"
    return 1
  fi
  event "$STEP" ok "" "唤醒状态=$state。" "Dozing 或 Asleep"
  log "熄屏后唤醒状态: $state"
}

{
  log "开始执行固定动作"
  if ! check_device; then
    event evidence_baseline failed shot_no_device "无法取得此刻画面：未确认一台已授权的目标手机。"
    exit 1
  fi
  log "使用 ADB: $ADB"
  log "等待秒数: $WAIT_SECONDS"

  log "手机已连接并授权"

  # If the controller exits, finish quietly on the already selected device.
  # Ignore a closed event pipe; never restart the task or choose another target.
  trap '' PIPE
  PHONE_EXIT=0
  if unlock_screen; then
    foreground_helper evidence evidence_baseline || true
    if open_feishu; then
      wait_after_feishu_open || PHONE_EXIT=1
    else
      PHONE_EXIT=1
    fi
    if (( PHONE_EXIT != 0 )); then
      foreground_helper evidence evidence_before_close || true
    fi
    if (( PHONE_EXIT == 0 )); then
      close_feishu normal || PHONE_EXIT=1
    else
      close_feishu recovery || PHONE_EXIT=1
    fi
  else
    PHONE_EXIT=1
    foreground_helper evidence evidence_baseline || true
  fi
  if (( PHONE_EXIT != 0 )); then
    foreground_helper evidence evidence_before_screen || true
  fi
  if ! lock_screen; then
    PHONE_EXIT=1
    foreground_helper evidence evidence_after_screen_failure || true
  fi
  (( PHONE_EXIT == 0 )) || exit 1
  log "全部步骤完成"
  if (( LEGACY_MAIL && VERIFICATION_EXIT == 0 )); then
    event mail failed mail_executor_legacy "请重启飞书闹钟后再验证邮件。本次没有发送。"
    log "旧入口不发送邮件，请从应用执行。"
    VERIFICATION_EXIT=11
  fi
  # App callers distinguish verification errors from a failure of the phone actions.
  if (( REPORT_VERIFICATION )); then
    exit "$VERIFICATION_EXIT"
  fi
  if (( VERIFICATION_EXIT != 0 )); then
    exit 1
  fi
}

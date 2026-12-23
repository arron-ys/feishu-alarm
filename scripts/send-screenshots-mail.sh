#!/bin/zsh
# 把一对调试截图发到指定邮箱。
# 用法：
#   ./scripts/send-screenshots-mail.sh 收件人 标题 图片1 图片2

set -euo pipefail

TO="${1:-}"
SUBJECT="${2:-飞书闹钟截图}"
SHOT1="${3:-}"
SHOT2="${4:-}"

if [[ -z "$TO" || -z "$SHOT1" || -z "$SHOT2" ]]; then
  echo "用法: $0 收件人 标题 图片1 图片2" >&2
  exit 2
fi

if [[ ! -f "$SHOT1" || ! -f "$SHOT2" ]]; then
  echo "截图文件不存在" >&2
  exit 1
fi

BODY="闹钟截图已完成。
第一张：$(basename "$SHOT1")
第二张：$(basename "$SHOT2")"

osascript - "$TO" "$SUBJECT" "$BODY" "$SHOT1" "$SHOT2" <<'EOF'
on run argv
  set recipientAddress to item 1 of argv
  set mailSubject to item 2 of argv
  set mailBody to item 3 of argv
  set shot1 to POSIX file (item 4 of argv)
  set shot2 to POSIX file (item 5 of argv)

  tell application "Mail"
    set newMessage to make new outgoing message with properties {subject:mailSubject, content:mailBody & return & return, visible:false}
    tell newMessage
      make new to recipient at end of to recipients with properties {address:recipientAddress}
      tell content
        make new attachment with properties {file name:shot1} at after the last paragraph
        make new attachment with properties {file name:shot2} at after the last paragraph
      end tell
    end tell
    send newMessage
  end tell
end run
EOF

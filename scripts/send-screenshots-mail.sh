#!/bin/zsh
# Accept the previous two-image contract while a running scheduler upgrades.
set -euo pipefail
if [[ "$1" == "--report" ]]; then
  shift
  (( $# >= 3 && $# <= 7 )) || exit 2
  TO="$1"
  SUBJECT="$2"
  BODY="$3"
  shift 3
else
  (( $# == 4 )) || exit 2
  TO="$1"
  SUBJECT="$2"
  BODY="飞书验证截图见附件。"
  shift 2
fi
[[ -n "$TO" && -n "$SUBJECT" && -n "$BODY" ]] || exit 2
for shot in "$@"; do
  [[ -s "$shot" ]] || exit 1
done

exec /usr/bin/osascript - "$TO" "$SUBJECT" "$BODY" "$@" <<'EOF'
on run argv
  set recipientAddress to item 1 of argv
  set mailSubject to item 2 of argv
  set mailBody to item 3 of argv
  set photos to {}
  repeat with i from 4 to count of argv
    set end of photos to POSIX file (item i of argv)
  end repeat
  with timeout of 15 seconds
  tell application "Mail"
    set newMessage to make new outgoing message with properties {subject:mailSubject, content:mailBody & return & return, visible:false}
    tell newMessage
      make new to recipient at end of to recipients with properties {address:recipientAddress}
      tell content
        repeat with photo in photos
          make new attachment with properties {file name:(contents of photo)} at after the last paragraph
        end repeat
      end tell
    end tell
    if not (send newMessage) then error "Mail 未确认发送" number -1712
  end tell
  end timeout
end run
EOF

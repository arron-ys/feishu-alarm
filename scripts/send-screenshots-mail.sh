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
  [[ -f "$shot" && -s "$shot" ]] || exit 1
done

exec /usr/bin/osascript - "$TO" "$SUBJECT" "$BODY" "$@" <<'EOF'
-- Mail can expose two editor placeholders while the saved message has only one file.
on verifyDraft(newMessage, mailSubject, previousIDs, reportMarker, expectedNames)
  tell application "Mail"
    repeat with attempt from 1 to 3
      delay 1
      save newMessage
      repeat 4 times
        delay 0.25
        try
          set candidates to get every message of drafts mailbox whose subject is mailSubject
          repeat with candidate in candidates
            if (get id of candidate) is not in previousIDs and (content of candidate as text) contains reportMarker then
              set savedNames to get name of every mail attachment of candidate
              set savedSizes to get file size of every mail attachment of candidate
              set complete to (count of savedNames) = (count of expectedNames) and (count of savedSizes) = (count of expectedNames)
              repeat with expectedName in expectedNames
                if (contents of expectedName) is not in savedNames then set complete to false
              end repeat
              repeat with savedSize in savedSizes
                if (contents of savedSize) is not greater than 0 then set complete to false
              end repeat
              if complete then return
            end if
          end repeat
        on error errText number errCode
          -- A draft can be replaced while Mail saves it.
          if errCode is not -1728 then error errText number errCode
        end try
      end repeat
    end repeat
    error "Mail 草稿附件未通过核对，未发送。预期 " & (count of expectedNames) & " 张。" number -2701
  end tell
end verifyDraft

on run argv
  set recipientAddress to item 1 of argv
  set mailSubject to item 2 of argv
  set mailBody to item 3 of argv
  set photos to {}
  set expectedNames to {}
  repeat with i from 4 to count of argv
    set photoFile to (POSIX file (item i of argv)) as alias
    set end of photos to photoFile
    set end of expectedNames to name of (info for photoFile)
  end repeat
  with timeout of 15 seconds
  tell application "Mail"
    if photos is not {} then set previousIDs to get id of every message of drafts mailbox whose subject is mailSubject
    set newMessage to make new outgoing message with properties {subject:mailSubject, content:mailBody & return & return, visible:false}
    tell newMessage
      make new to recipient at end of to recipients with properties {address:recipientAddress}
      tell content
        repeat with photo in photos
          make new attachment with properties {file name:(contents of photo)} at after the last paragraph
        end repeat
      end tell
    end tell
    if photos is not {} then
      try
        my verifyDraft(newMessage, mailSubject, previousIDs, last paragraph of mailBody, expectedNames)
      on error errText number errCode
        try
          close newMessage saving no
        end try
        error errText number errCode
      end try
    end if
    if not (send newMessage) then error "Mail 未确认发送" number -1712
    return "attachments_verified=" & (count of photos)
  end tell
  end timeout
end run
EOF

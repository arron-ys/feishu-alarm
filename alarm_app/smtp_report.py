"""TLS only. Credentials never enter JSON, process arguments, events or exception text."""
from email.message import EmailMessage
from email.policy import SMTP
import hashlib
from pathlib import Path
import re
import smtplib
import ssl

from alarm_app import store
from alarm_app.run_log import read_json
from alarm_app.runtime import write_json
from alarm_app.report import artifact_path

TARGET = "FeishuAlarm/SMTP/"
ADDRESS = re.compile(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+")


def account():
    return read_json(store.DATA_DIR / "sender.json")


def identifier(config):
    value = "\n".join(str(config[k]) for k in ("host", "port", "mode", "sender"))
    return TARGET + hashlib.sha256(value.encode()).hexdigest()


def validate(config):
    if (not ADDRESS.fullmatch(config["sender"]) or not config["sender"].isascii()
            or not re.fullmatch(r"[A-Za-z0-9.-]+", config["host"])
            or config["mode"] not in ("SSL/TLS", "STARTTLS")
            or not 1 <= config["port"] <= 65535):
        raise ValueError("请检查发件邮箱、服务器和端口。")


def save(config, secret):
    import win32cred
    validate(config)
    if not secret:
        raise ValueError("请输入 SMTP 授权码。")
    old = account()
    key = identifier(config)
    win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": key,
                         "UserName": config["sender"], "CredentialBlob": secret,
                         "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
    try:
        write_json(store.DATA_DIR / "sender.json", {**config, "credential": key})
    except OSError:
        if old.get("credential") != key:
            forget({**config, "credential": key})
        raise
    if old and key != old.get("credential") and old.get("credential") == identifier(old):
        forget(old)


def forget(config):
    import pywintypes
    import win32cred
    if config and config.get("credential") == identifier(config):
        try:
            win32cred.CredDelete(config["credential"], win32cred.CRED_TYPE_GENERIC, 0)
        except (OSError, pywintypes.error) as exc:
            if getattr(exc, "winerror", None) != 1168:
                raise


def credentials():
    import win32cred
    config = account()
    validate(config)
    if config["credential"] != identifier(config):
        raise ValueError
    saved = win32cred.CredRead(config["credential"], win32cred.CRED_TYPE_GENERIC, 0)
    if saved["UserName"] != config["sender"]:
        raise ValueError
    # CredWrite accepts Unicode. CredRead can return the native UTF-16 buffer.
    value = saved["CredentialBlob"]
    if isinstance(value, bytes):
        value = value.decode("utf-16le")
    if not isinstance(value, str) or not value:
        raise ValueError
    return config, value.rstrip("\x00")


def build(journal, sender, recipient, subject, body, paths):
    message = EmailMessage(policy=SMTP)
    message["From"], message["To"], message["Subject"] = sender, recipient, subject
    message.set_content(body)
    keys = journal.summary["report_attachments"]
    if len(keys) != len(paths) or len(keys) > 4:
        raise ValueError
    for key, name in zip(keys, paths):
        item = journal.summary["steps"][key]["artifact"]
        path = artifact_path(journal.run_id, key, item)
        if not path or path != Path(name):
            raise ValueError
        data = path.read_bytes()
        if not data or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError
        message.add_attachment(data, maintype="image", subtype="png", filename=path.name)
    if [(part.get_filename(), bool(part.get_payload(decode=True))) for part in message.iter_attachments()] != [
            (Path(p).name, True) for p in paths]:
        raise ValueError
    return message


def connect(config, secret):
    context = ssl.create_default_context()
    host, port = config["host"], config["port"]
    implicit = config["mode"] == "SSL/TLS"
    client = (smtplib.SMTP_SSL(host, port, timeout=12, context=context) if implicit
              else smtplib.SMTP(host, port, timeout=12))
    try:
        if not implicit:
            client.starttls(context=context)
        client.login(config["sender"], secret)
        return client
    except Exception:
        client.close()
        raise


def submit(journal, recipient, subject, body, paths):
    def fail(code, text):
        journal.event("mail", "failed", code, text)
        return False

    try:
        config, secret = credentials()
    except Exception:
        return fail("mail_account", "发件账户或系统凭据不可用。")
    try:
        message = build(journal, config["sender"], recipient, subject, body, paths)
    except (OSError, ValueError, KeyError, TypeError):
        return fail("mail_attachments", "本次报告或附件未通过核对，未发送。")
    client = None
    try:
        client = connect(config, secret)
        refused = client.send_message(message, from_addr=config["sender"], to_addrs=[recipient])
        if refused:
            return fail("mail_refused", "服务器拒绝收件地址。")
    except smtplib.SMTPAuthenticationError:
        return fail("mail_auth", "发件账户认证失败。")
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException):
        return fail("mail_refused", "邮件服务器拒绝请求。")
    except (OSError, ValueError, RuntimeError):
        if client is not None:
            return fail("mail_unconfirmed", "提交结果未知，不自动重发。")
        return fail("mail_submit", "未能建立加密连接或登录邮件服务器。")
    finally:
        if client is not None:
            client.close()
    journal.event("mail", "submitted", observed=f"已核对 {len(paths)} 张附件。服务器已接受，收件未确认。")
    return True

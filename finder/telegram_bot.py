"""The Telegram side: people tap a link on the website, the bot links the alert to them.

Commands: /start <code> (from the website button), /list, /stop.
Runs as a background thread using long polling, so no public URL or webhook is needed.
"""
from __future__ import annotations

import html
import logging
import threading
import time

import requests

from . import config
from .store import LimitReached, MAX_ACTIVE_PER_USER, Store

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"


class Bot:
    def __init__(self, token: str, store: Store, site_url: str = "", on_new_alert=None, session=None):
        self.token, self.store, self.site_url = token, store, site_url
        self.http = session or requests.Session()
        self.username: str | None = None
        self.on_new_alert = on_new_alert          # called with the alert after someone confirms
        self._offset = 0

    # ------------------------------------------------------------------ plumbing
    def call(self, method: str, **params):
        r = self.http.post(API.format(token=self.token, method=method), json=params, timeout=40)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "Telegram error"))
        return data["result"]

    def send(self, chat_id: int, text: str, buttons: list[list[dict]] | None = None) -> bool:
        params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        try:
            self.call("sendMessage", **params)
            return True
        except Exception as e:
            log.warning("send to %s failed: %s", chat_id, e)
            return False

    def link_for(self, alert_id: str) -> str:
        return f"https://t.me/{self.username}?start={alert_id}" if self.username else ""

    # ------------------------------------------------------------------ handlers
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            return self._on_button(update["callback_query"])
        msg = update.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat = msg.get("chat") or {}
        if chat.get("type") != "private" or not text:
            return
        chat_id = chat["id"]
        name = (msg.get("from") or {}).get("first_name", "")
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/start":
            self._on_start(chat_id, name, arg.strip())
        elif cmd == "/list":
            self._on_list(chat_id)
        elif cmd == "/stop":
            self._on_stop(chat_id, arg.strip())
        else:
            self.send(chat_id, self._help())

    def _help(self) -> str:
        site = f'\nSearch a route on <a href="{self.site_url}">the website</a> and tap <b>Alert me on Telegram</b>.' \
            if self.site_url else "\nSearch a route on the website and tap <b>Alert me on Telegram</b>."
        return ("I watch flight prices and message you when they drop." + site +
                "\n\n/list shows your alerts\n/stop turns them off")

    def _on_start(self, chat_id: int, name: str, code: str) -> None:
        if not code:
            self.send(chat_id, f"Hi {html.escape(name)} 👋 " + self._help())
            return
        try:
            a = self.store.activate(code, chat_id, name)
        except LimitReached:
            self.send(chat_id, f"You already have {MAX_ACTIVE_PER_USER} alerts, the maximum. "
                               "Send /list and stop one first.")
            return
        except KeyError:
            self.send(chat_id, "That alert link has expired or was already used. "
                               "Search the route again and tap the button once more.")
            return
        target = f", or when it goes under <b>{a['target']:,.0f} {a['currency'].upper()}</b>" if a.get("target") else ""
        self.send(chat_id, f"✅ Watching <b>{html.escape(a['label'])}</b> ({a['period']}).\n"
                           f"I'll message you when the price drops by {config.DROP_ALERT_PCT:.0f}% or more{target}. "
                           f"I check every {config.WATCH_EVERY_HOURS:g} hours.")
        if self.on_new_alert:
            threading.Thread(target=self.on_new_alert, args=(a,), daemon=True).start()

    def _on_list(self, chat_id: int) -> None:
        alerts = self.store.active_for(chat_id)
        if not alerts:
            self.send(chat_id, "You have no alerts. " + self._help())
            return
        lines, buttons = ["<b>Your alerts</b>"], []
        for i, a in enumerate(alerts, 1):
            now = f"now {a['last']:,.0f}, best {a['best']:,.0f} {a['currency'].upper()}" if a.get("last") else "first check soon"
            lines.append(f"{i}. {html.escape(a['label'])} ({a['period']}): {now}")
            buttons.append([{"text": f"Stop {i}: {a['origin']}→{a['dest']}", "callback_data": f"stop:{a['id']}"}])
        self.send(chat_id, "\n".join(lines), buttons)

    def _on_stop(self, chat_id: int, arg: str) -> None:
        if arg.lower() == "all":
            n = self.store.stop_all(chat_id)
            self.send(chat_id, f"Stopped {n} alert(s).")
        else:
            self._on_list(chat_id) if self.store.active_for(chat_id) else self.send(chat_id, "You have no alerts.")

    def _on_button(self, q: dict) -> None:
        chat_id = q["message"]["chat"]["id"]
        data = q.get("data", "")
        ok = data.startswith("stop:") and self.store.stop(data[5:], chat_id)
        try:
            self.call("answerCallbackQuery", callback_query_id=q["id"], text="Stopped" if ok else "Already stopped")
        except Exception:
            pass
        if ok:
            self._on_list(chat_id)

    # ------------------------------------------------------------------ loop
    def start(self) -> threading.Thread | None:
        try:
            self.username = self.call("getMe")["username"]
            self.call("setMyCommands", commands=[
                {"command": "list", "description": "Your price alerts"},
                {"command": "stop", "description": "Stop alerts"}])
        except Exception as e:
            log.error("Telegram bot not started: %s", e)
            return None
        log.info("Telegram bot @%s is listening", self.username)
        t = threading.Thread(target=self._loop, name="telegram", daemon=True)
        t.start()
        return t

    def _loop(self) -> None:
        while True:
            try:
                updates = self.call("getUpdates", offset=self._offset, timeout=30,
                                    allowed_updates=["message", "callback_query"])
                for u in updates:
                    self._offset = u["update_id"] + 1
                    try:
                        self.handle(u)
                    except Exception:
                        log.exception("update failed")
            except Exception as e:
                msg = str(e)
                if "Conflict" in msg:
                    log.error("Another program is using this bot token (Telegram 'Conflict'). "
                              "Stop the old one, e.g. the legacy bot on Railway.")
                    time.sleep(60)
                else:
                    log.warning("Telegram polling error: %s", e)
                    time.sleep(5)

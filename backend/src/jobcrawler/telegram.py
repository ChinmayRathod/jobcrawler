"""Small Telegram Bot API client. Never include tokens or raw responses in errors."""

import re
import threading

import requests


class TelegramError(Exception):
    def __init__(self, message, *, retryable=False, retry_after=None, uncertain=False):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.uncertain = uncertain


def validate_token(token):
    if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,200}", token):
        raise ValueError("Enter the bot token supplied by BotFather.")
    return token


class TelegramClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()
        self.lock = threading.Lock()

    def _call(self, token, method, payload):
        validate_token(token)
        sending = method == "sendMessage"
        try:
            with self.lock:
                response = self.session.post(
                    f"https://api.telegram.org/bot{token}/{method}", json=payload,
                    timeout=(10, 20), allow_redirects=False,
                )
        except requests.ConnectTimeout:
            raise TelegramError("Could not connect to Telegram; delivery will be retried.", retryable=True) from None
        except requests.RequestException:
            raise TelegramError(
                "Telegram did not confirm the request. Check the chat before retrying.",
                uncertain=sending, retryable=not sending,
            ) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if response.status_code == 200 and data.get("ok") is True:
            return data.get("result")
        code = data.get("error_code", response.status_code)
        if code == 429:
            parameters = data.get("parameters")
            seconds = parameters.get("retry_after", 60) if isinstance(parameters, dict) else 60
            if type(seconds) is not int or seconds < 1:
                seconds = 60
            raise TelegramError("Telegram rate limit reached; waiting before retrying.",
                                retryable=True, retry_after=seconds)
        messages = {
            400: "Telegram rejected the request. Check the chat ID and start a conversation with the bot.",
            401: "Telegram rejected the bot token. Update it in Telegram setup.",
            403: "The bot cannot message this chat. Unblock it and send /start in Telegram.",
            404: "Telegram could not find this bot. Check the bot token.",
            409: "This bot uses a webhook or another update reader. Enter your chat ID manually or use a separate bot.",
        }
        if code in messages:
            raise TelegramError(messages[code])
        if data.get("ok") is False:
            raise TelegramError("Telegram rejected the request temporarily.", retryable=True)
        raise TelegramError("Telegram did not confirm delivery. Check the chat before retrying.",
                            uncertain=sending, retryable=not sending)

    def send(self, token, chat_id, text):
        result = self._call(token, "sendMessage", {
            "chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True},
        })
        if not isinstance(result, dict) or type(result.get("message_id")) is not int:
            raise TelegramError("Telegram did not return a delivery receipt. Check the chat before retrying.", uncertain=True)
        return result["message_id"]

    def chats(self, token):
        # No offset: discovering a chat must not consume updates for another client.
        updates = self._call(token, "getUpdates", {"timeout": 0, "limit": 100})
        if not isinstance(updates, list):
            raise TelegramError("Telegram returned an unexpected chat list. Enter your chat ID manually.")
        chats = {}
        for update in updates:
            if not isinstance(update, dict):
                continue
            message = update.get("message")
            chat = message.get("chat") if isinstance(message, dict) else None
            if not isinstance(chat, dict):
                continue
            if chat.get("type") == "private" and type(chat.get("id")) is int:
                chats[str(chat["id"])] = {"id": str(chat["id"]),
                    "label": str(chat.get("first_name") or chat.get("username") or "Private chat")[:100]}
        return list(chats.values())

    def close(self):
        self.session.close()

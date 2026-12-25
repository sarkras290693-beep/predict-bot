"""Публикация прогнозов в мессенджер MAX (Bot API, platform-api2.max.ru).

Особенности MAX Bot API:
  • токен передаётся ТОЛЬКО в заголовке Authorization (без «Bearer»);
  • домен — только platform-api2.max.ru;
  • текст сообщения до 4000 символов, не более 2 сообщений в секунду в один чат;
  • chat_id канала/чата узнаётся из события bot_added/bot_started (long polling
    или вебхук) — отдельного «списка чатов» в API нет;
  • TLS-сертификат сервера подписан корневым сертификатом Минцифры, поэтому
    его нужно добавить в доверенные (файлы лежат в папке certs/).

Наш бот только ПУБЛИКУЕТ в MAX (не читает сообщения), поэтому вебхук и
long polling в постоянной работе не нужны — они используются один раз,
чтобы узнать chat_id (см. max_setup.py).
"""
from __future__ import annotations

import asyncio
import ssl
from pathlib import Path
from typing import Optional

import aiohttp

import config

MAX_API = "https://platform-api2.max.ru"
MAX_TEXT_LIMIT = 4000
MIN_INTERVAL_PER_CHAT = 0.55  # 2 сообщения в секунду максимум


def _ssl_context() -> ssl.SSLContext:
    """Контекст с сертификатами Минцифры (без них MAX не открывается)."""
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    certs_dir = Path(config.BASE_DIR) / "certs"
    for name in ("russian_trusted_root_ca_pem.crt", "russian_trusted_sub_ca_pem.crt"):
        path = certs_dir / name
        if path.exists():
            try:
                ctx.load_verify_locations(str(path))
            except Exception:
                pass
    return ctx


def _plain(text: str) -> str:
    """MAX не понимает telegram-Markdown → убираем разметку."""
    out = text.replace("*", "").replace("`", "")
    # подчёркивания только парные (дисклеймер в _italic_)
    parts = out.split("_")
    if len(parts) > 1 and len(parts) % 2 == 1:
        out = "".join(p if i % 2 == 0 else p for i, p in enumerate(parts))
    return out.strip()[:MAX_TEXT_LIMIT]


class MaxPublisher:
    """Отправка прогнозов в канал/чат MAX."""

    def __init__(self, token: str, chat_ids: list[str],
                 session: aiohttp.ClientSession | None = None) -> None:
        self.token = token
        self.chat_ids = [c for c in chat_ids if c]
        self._session = session
        self._own_session = session is None
        self._ssl = _ssl_context()
        self._last: dict[str, float] = {}

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_ids)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._own_session and self._session is not None:
            await self._session.close()
            self._session = None

    def _headers(self) -> dict:
        return {"Authorization": self.token, "Content-Type": "application/json"}

    async def get_me(self) -> dict:
        session = await self._get_session()
        async with session.get(f"{MAX_API}/me", headers=self._headers(),
                               ssl=self._ssl, timeout=aiohttp.ClientTimeout(total=20)) as r:
            data = await r.json(content_type=None)
            if r.status != 200:
                raise RuntimeError(f"MAX /me: HTTP {r.status} {data}")
            return data

    async def send(self, text: str, chat_id: Optional[str] = None) -> bool:
        """Отправить текст в канал/чат. Возвращает True при успехе."""
        session = await self._get_session()
        target = str(chat_id or (self.chat_ids[0] if self.chat_ids else ""))
        if not target:
            return False

        # не чаще 2 сообщений в секунду в один чат
        now = asyncio.get_event_loop().time()
        wait = MIN_INTERVAL_PER_CHAT - (now - self._last.get(target, 0.0))
        if wait > 0:
            await asyncio.sleep(wait)
        self._last[target] = asyncio.get_event_loop().time()

        url = f"{MAX_API}/messages?chat_id={target}"
        payload = {"text": _plain(text)}
        async with session.post(url, json=payload, headers=self._headers(),
                                ssl=self._ssl, timeout=aiohttp.ClientTimeout(total=30)) as r:
            body = await r.text()
            if r.status != 200:
                raise RuntimeError(f"MAX POST /messages: HTTP {r.status} {body[:300]}")
            return True

    async def broadcast(self, text: str) -> int:
        """Во все настроенные чаты MAX. Возвращает число успешных отправок."""
        ok = 0
        for chat_id in self.chat_ids:
            try:
                if await self.send(text, chat_id):
                    ok += 1
            except Exception as e:
                log_msg = f"MAX {chat_id}: {e}"
                try:
                    import logging
                    logging.getLogger("livepred").warning(log_msg)
                except Exception:
                    pass
        return ok


async def wait_for_chat_id(token: str, timeout: int = 120) -> list[dict]:
    """Ожидание события bot_added/bot_started, чтобы узнать chat_id.

    Long polling: GET /updates с параметром marker. Используется один раз,
    когда бот только добавлен в канал MAX.
    """
    ssl_ctx = _ssl_context()
    headers = {"Authorization": token}
    found: list[dict] = []
    marker = None
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    async with aiohttp.ClientSession() as session:
        while loop.time() < deadline:
            url = f"{MAX_API}/updates?timeout=30&limit=100"
            if marker is not None:
                url += f"&marker={marker}"
            try:
                async with session.get(url, headers=headers, ssl=ssl_ctx,
                                       timeout=aiohttp.ClientTimeout(total=45)) as r:
                    data = await r.json(content_type=None)
                    if r.status != 200:
                        raise RuntimeError(f"MAX /updates: HTTP {r.status} {data}")
            except Exception as e:
                print(f"  ошибка опроса: {e}")
                await asyncio.sleep(3)
                continue
            marker = data.get("marker", marker)
            for upd in data.get("updates") or []:
                utype = upd.get("update_type")
                chat = upd.get("chat") or {}
                if utype in ("bot_added", "bot_started", "message_created") and chat.get("chat_id"):
                    found.append({
                        "update_type": utype,
                        "chat_id": chat.get("chat_id"),
                        "title": chat.get("title"),
                        "type": chat.get("type"),
                    })
            if found:
                return found
    return found

"""Внутренняя шина событий: сервер -> браузер через SSE.

Фоновые потоки (синхронизация почты, анализатор) публикуют события,
а открытые вкладки получают их одним долгоживущим соединением вместо
периодического опроса (меньше нагрузки на батарею).
"""
from __future__ import annotations

import asyncio
from typing import AsyncIterator

_subscribers: set[asyncio.Queue] = set()
_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Запоминает цикл событий приложения (вызывается при старте)."""
    global _loop
    _loop = loop


def publish(event: dict) -> None:
    """Публикует событие из любого потока (безопасно для фоновых воркеров)."""
    loop = _loop
    if loop is None or loop.is_closed():
        return

    def deliver() -> None:
        for queue in list(_subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    try:
        loop.call_soon_threadsafe(deliver)
    except RuntimeError:
        pass


async def subscribe() -> AsyncIterator[dict]:
    """Поток событий для одного SSE-подключения."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    _subscribers.add(queue)
    try:
        while True:
            yield await queue.get()
    finally:
        _subscribers.discard(queue)

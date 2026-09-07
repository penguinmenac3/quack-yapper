from __future__ import annotations

import asyncio
from collections.abc import Callable

from quack_yapper.dictation import DictationController


async def run_timed_dictation(
    controller: DictationController,
    seconds: float,
    on_text: Callable[[str], None],
    on_status: Callable[[str], None] = print,
) -> str:
    if seconds <= 0:
        raise ValueError("seconds must be positive")

    async def stop_later() -> None:
        await asyncio.sleep(seconds)
        await controller.stop()

    on_status("START")
    stopper = asyncio.create_task(stop_later())
    try:
        async for text in controller.run():
            on_text(text)
    finally:
        if not stopper.done():
            stopper.cancel()
        await asyncio.gather(stopper, return_exceptions=True)
        await controller.stop()
        on_status("STOP")
    return controller.transcript

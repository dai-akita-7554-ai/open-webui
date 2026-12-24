"""Cancel foreground work when an HTTP client leaves before response headers."""

import asyncio

from fastapi import HTTPException


async def while_connected(operation, disconnected):
    if disconnected is None:
        return await operation()
    if await disconnected():
        raise HTTPException(499)
    task = asyncio.create_task(operation())
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.25)
            if await disconnected():
                raise HTTPException(499)
        return task.result()
    finally:
        # Wait for subprocess/network cleanup even on timeout or task cancellation.
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)

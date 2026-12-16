"""Forward only assistant text, never raw model events, diagnostics or hidden reasoning."""

import json

from starlette.responses import StreamingResponse


async def lines(iterator):
    pending = b''
    async for chunk in iterator:
        pending += chunk.encode() if isinstance(chunk, str) else chunk
        while b'\n' in pending:
            line, pending = pending.split(b'\n', 1)
            yield line.strip()
        if len(pending) > 8_000_000:
            raise ValueError('Oversized event')
    if pending:
        yield pending.strip()


def answer_stream(response: StreamingResponse):
    async def events():
        finished = False
        try:
            async for line in lines(response.body_iterator):
                if not line.startswith(b'data:'):
                    continue
                data = line[5:].strip()
                if data == b'[DONE]':
                    finished = True
                    break
                if not data:
                    continue
                event = json.loads(data)
                if event.get('error'):
                    raise ValueError()
                if not event.get('choices'):
                    continue
                choice = event['choices'][0]
                if choice.get('finish_reason') == 'error':
                    raise ValueError()
                content = (choice.get('delta') or {}).get('content')
                if isinstance(content, str) and content:
                    yield json.dumps({'text': content}, ensure_ascii=False) + '\n'
                if choice.get('finish_reason'):
                    finished = True
        except Exception:
            finished = False
        finally:
            close = getattr(response.body_iterator, 'aclose', None)
            if close:
                await close()
        yield '{"done":true}\n' if finished else '{"error":true}\n'

    return StreamingResponse(
        events(),
        media_type='application/x-ndjson',
        headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
        background=response.background,
    )

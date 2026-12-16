import json
from unittest import IsolatedAsyncioTestCase

from open_webui.utils.vault_stream import answer_stream
from starlette.responses import StreamingResponse


class VaultStreamingTests(IsolatedAsyncioTestCase):
    def response(self, payload):
        async def body():
            try:
                for n in range(0, len(payload), 2):
                    yield payload[n : n + 2]
            finally:
                self.closed = True

        return answer_stream(StreamingResponse(body()))

    async def test_only_text_and_completion(self):
        payload = (
            'data: {"choices":[{"delta":{"reasoning_content":"hidden","content":"本文"}}]}\r\n\r\ndata: [DONE]\n\n'
        )
        response = self.response(payload.encode())
        self.assertEqual(response.headers['cache-control'], 'no-store')
        events = [json.loads(s) async for s in response.body_iterator]
        self.assertEqual(events, [{'text': '本文'}, {'done': True}])
        self.assertTrue(self.closed)

    async def test_cancel_closes_provider(self):
        response = self.response(b'data: {"choices":[{"delta":{"content":"word"}}]}\n\ndata: [DONE]\n')
        await anext(response.body_iterator)
        await response.body_iterator.aclose()
        self.assertTrue(self.closed)

    async def test_truncated_and_error_streams(self):
        for payload in [b'', b'data: {"error":"private text"}\n', b'data: invalid\n']:
            response = self.response(payload)
            self.assertEqual([json.loads(s) async for s in response.body_iterator], [{'error': True}])

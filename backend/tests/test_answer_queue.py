import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from open_webui.utils.answer_queue import AnswerQueue, answering


class AnswerQueueTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.queue = AnswerQueue(2)
        self.first = await self.queue.enter('one')
        self.second = await self.queue.enter('two')

    async def submit(self, message_id=None, disconnected=None):
        with answering(message_id):
            task = asyncio.create_task(self.queue.enter('same', disconnected))
        await asyncio.sleep(0)
        return task

    async def test_counts_only_earlier_waiting_questions(self):
        title = await self.submit()
        a = await self.submit('a')
        b = await self.submit('b')
        c = await self.submit('c')
        self.assertIsNone(self.queue.ahead('other', 'b'))
        self.assertEqual([self.queue.ahead('same', key) for key in 'abc'], [0, 1, 2])
        self.first.release()
        self.first.release()
        self.assertFalse(a.done())
        self.second.release()
        self.assertIsNone(self.queue.ahead('same', 'a'))
        self.assertEqual(self.queue.ahead('same', 'c'), 1)
        (await title).release()
        (await a).release()
        (await b).release()
        (await c).release()
        self.assertFalse(self.queue.active)

    async def test_load_counts_exclude_internal_tasks(self):
        title = await self.submit()
        answer = await self.submit('a')
        self.assertEqual(self.queue.counts(), {'generating': 0, 'waiting': 1})
        self.first.release()
        self.second.release()
        self.assertEqual(self.queue.counts(), {'generating': 1, 'waiting': 0})
        (await title).release()
        (await answer).release()
        self.assertEqual(self.queue.counts(), {'generating': 0, 'waiting': 0})

    async def test_cancel_and_cancel_during_handoff(self):
        a = await self.submit('a')
        b = await self.submit('b')
        c = await self.submit('c')
        a.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await a
        self.assertEqual(self.queue.ahead('same', 'c'), 1)
        self.first.release()
        b.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await b
        (await asyncio.wait_for(c, 1)).release()
        self.assertEqual(self.queue.active, {self.second})

    async def test_disconnect_before_or_at_admission(self):
        for grant in (False, True):
            a = await self.submit('a', AsyncMock(return_value=True))
            if grant:
                self.second.release()
            with self.assertRaises(ConnectionAbortedError):
                await asyncio.wait_for(a, 2)
            self.assertFalse(self.queue.waiting)
        self.assertEqual(self.queue.active, {self.first})

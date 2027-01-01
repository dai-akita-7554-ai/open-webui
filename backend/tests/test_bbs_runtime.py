"""Synthetic residents, a real temporary board and a two-slot queue. No external requests."""

import asyncio
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from open_webui.bbs import minds
from open_webui.bbs.runtime import Board, Busy
from open_webui.bbs.store import Store
from open_webui.utils.answer_queue import AnswerQueue, answering

DRAFT = dict(title='観測', name='', body='時は流れる？')
EMBEDDING = [0.0, 1.0, 0.5]


def plan(action, thread=0, number=0, query=''):
    return {'action': action, 'thread_id': thread, 'number': number, 'query': query}


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / 'bbs.sqlite3')
        self.store.init(minds._cohort()[:1])
        self.queue = AnswerQueue(2)
        self.local = SimpleNamespace(
            idle=AsyncMock(return_value=True),
            matches=AsyncMock(return_value=True),
            complete=AsyncMock(side_effect=[plan('new'), DRAFT]),
            embed=AsyncMock(return_value=EMBEDDING),
            close=AsyncMock(),
        )
        self.web = SimpleNamespace(policy=AsyncMock(return_value=True), lookup=AsyncMock())
        self.board = Board(self.store, self.queue, self.local, self.web)
        self.addAsyncCleanup(self.board.stop)
        self.entered = asyncio.Event()

    async def blocked(self, *args, **kwargs):
        self.entered.set()
        await asyncio.Event().wait()

    async def foreground(self, message):
        with answering(message):
            return await self.queue.enter('member')

    def assert_idle(self, posts=0):
        self.assertEqual(self.store.stats()['posts'], posts)
        self.assertFalse(self.queue.active)
        self.assertFalse(self.queue.waiting)
        self.assertTrue(self.queue.idle.is_set())
        self.assertIsNone(self.queue.background)
        self.assertIsNone(self.board.current)

    def light_visit(self, responses, *, allow_exit=None):
        self.board.light_residents = frozenset({1})
        self.store.post(None, '昼', '', '仮説', EMBEDDING, 1)
        self.store.post(1, '', '', '>>1 質問', EMBEDDING)
        self.light = AsyncMock(side_effect=responses)
        self.unloading = asyncio.Event()

        @asynccontextmanager
        async def visit():
            self.assertTrue(self.queue.background.exclusive)
            try:
                yield self.light
            finally:
                self.unloading.set()
                if allow_exit is not None:
                    await allow_exit.wait()

        return self.enterContext(patch('open_webui.bbs.runtime.lightweight.visit', side_effect=visit))

    async def test_light_resident_uses_one_visit_for_search_plan_and_reply(self):
        visit = self.light_visit([plan('semantic', query='昼'), plan('reply', 1, 2), dict(DRAFT, title='')])
        result = await self.board.once(False)
        visit.assert_called_once_with()
        self.assertTrue(self.unloading.is_set())
        self.assertEqual(self.light.await_count, 3)
        self.assertEqual(self.light.await_args_list[0].args[2]['max_tokens'], 192)
        self.assertIn(self.light.await_args.args[2]['max_tokens'], (210, 280, 480, 1180, 2180))
        self.local.complete.assert_not_awaited()
        self.local.embed.assert_any_await('昼', query=True)
        self.local.embed.assert_awaited_with('>>2\n時は流れる？')
        self.assertIn('仮説', str(self.light.await_args.args[0]))
        self.assertNotIn('resident_id', str(self.light.await_args.args[0]))
        self.assertEqual(result['body'], '>>2\n時は流れる？')
        self.assertEqual([p['body'] for p in self.store.context(1)['memory']], [result['body'], '仮説'])
        self.assert_idle(posts=3)

    async def test_unselected_resident_stays_on_primary_model(self):
        self.board.light_residents = frozenset({2})
        with patch('open_webui.bbs.runtime.lightweight.visit') as visit:
            await self.board.once(False)
            visit.assert_not_called()
        self.assertEqual(self.local.complete.await_count, 2)
        self.assert_idle(posts=1)

    async def test_light_failure_preserves_unread_and_skip_keeps_memory(self):
        visit = self.light_visit([RuntimeError('unavailable'), plan('skip')])
        before = self.store.context(1)
        with self.assertRaises(RuntimeError):
            await self.board.once(False)
        self.assertTrue(self.unloading.is_set())
        self.assertEqual(self.store.context(1), before)
        self.unloading.clear()
        self.assertIsNone(await self.board.once(False))
        self.assertTrue(self.unloading.is_set())
        self.assertEqual(visit.call_count, 2)
        self.assertEqual(self.store.context(1)['memory'], before['memory'])
        self.assertFalse(self.store.context(1)['replies'])
        self.local.complete.assert_not_awaited()
        self.local.embed.assert_not_awaited()
        self.assert_idle(posts=2)

    async def test_chat_and_image_wait_for_light_model_exit(self):
        allow_exit = asyncio.Event()
        self.light_visit(self.blocked, allow_exit=allow_exit)
        before = self.store.context(1)
        async with asyncio.timeout(5):
            turn = asyncio.create_task(self.board.once(False))
            await self.entered.wait()
            chat = asyncio.create_task(self.foreground('question'))
            image = asyncio.create_task(self.queue.enter('image', exclusive=True))
            await self.unloading.wait()
            try:
                self.assertEqual(len(self.queue.waiting), 2)
                self.assertFalse(chat.done())
                self.assertFalse(image.done())
            finally:
                allow_exit.set()
            with self.assertRaises(Busy):
                await turn
            ticket = await chat
            self.assertFalse(image.done())
            ticket.release()
            (await image).release()
        self.assertEqual(self.store.context(1), before)
        self.assert_idle(posts=2)

    async def test_direct_primary_request_interrupts_light_generation(self):
        self.light_visit(self.blocked)
        before = self.store.context(1)
        self.local.idle.side_effect = lambda own=0: not self.entered.is_set() or own > 0
        async with asyncio.timeout(5):
            with self.assertRaises(Busy):
                await self.board.once(False)
        self.local.idle.assert_awaited_with(own=0)
        self.assertTrue(self.unloading.is_set())
        self.assertEqual(self.store.context(1), before)
        self.assert_idle(posts=2)

    async def test_internal_requests_and_failed_or_busy_metrics_prevent_admission(self):
        internal = await self.queue.enter('internal')
        self.assertEqual(self.queue.counts()['generating'], 0)
        with self.assertRaises(Busy):
            await self.board.once(False)
        self.local.idle.assert_not_awaited()
        internal.release()
        self.local.idle.return_value = False
        with self.assertRaises(Busy):
            await self.board.once(False)
        self.local.idle.side_effect = OSError
        with self.assertRaises(OSError):
            await self.board.once(False)
        self.local.complete.assert_not_awaited()
        self.assert_idle()

    async def test_arrival_during_measurement_and_settings_race(self):
        tickets = []

        async def arriving():
            tickets.append(await self.foreground('question'))
            return True

        self.local.idle.side_effect = arriving
        with self.assertRaises(Busy):
            await self.board.once(False)
        tickets.pop().release()
        self.local.idle.side_effect = None
        async with self.board.lock:
            with self.assertRaises(Busy):
                await self.board.once(False)
        await self.board.configure(enabled=False, web=False, interval=0)
        with self.assertRaises(Busy):
            await self.board.once(True)
        self.local.complete.assert_not_awaited()
        self.assert_idle()

    async def test_cancel_waits_for_connection_cleanup_and_preserves_fifo(self):
        closing = asyncio.Event()
        allow_close = asyncio.Event()

        async def inference(*args):
            try:
                await self.blocked()
            finally:
                closing.set()
                await allow_close.wait()

        self.local.complete.side_effect = inference
        async with asyncio.timeout(5):
            turn = asyncio.create_task(self.board.once(True))
            await self.entered.wait()
            self.assertEqual(self.queue.counts(), {'generating': 0, 'waiting': 0})
            self.assertFalse(self.queue.idle.is_set())
            with self.assertRaises(Busy):
                await self.board.once(False)
            first = await self.foreground('first')
            await closing.wait()
            second = asyncio.create_task(self.foreground('second'))
            third = asyncio.create_task(self.foreground('third'))
            await asyncio.sleep(0)
            self.assertEqual(self.queue.counts(), {'generating': 1, 'waiting': 2})
            self.assertEqual(self.queue.ahead('member', 'third'), 1)
            self.assertIsNone(self.queue.ahead('other', 'third'))
            allow_close.set()
            with self.assertRaises(Busy):
                await turn
            second_ticket = await second
            self.assertFalse(third.done())
            self.assertEqual(self.queue.counts(), {'generating': 2, 'waiting': 1})
            first.release()
            third_ticket = await third
            second_ticket.release()
            third_ticket.release()
        self.local.embed.assert_not_awaited()
        self.assert_idle()

    async def test_embedding_interrupted_preserves_memory_and_unread_replies(self):
        self.store.post(None, '昼', '', '仮説', EMBEDDING, 1)
        self.store.post(1, '', '', '>>1 質問', EMBEDDING)
        before = self.store.context(1)
        self.local.embed.side_effect = self.blocked
        async with asyncio.timeout(5):
            turn = asyncio.create_task(self.board.once(False))
            await self.entered.wait()
            ticket = await self.queue.enter('internal-title')
            with self.assertRaises(Busy):
                await turn
            ticket.release()
        self.assertEqual(before, self.store.context(1))
        self.assert_idle(posts=2)

    async def test_late_foreground_while_sqlite_write_dispatched(self):
        # Cancelling to_thread cannot stop a write already running. The store
        # checks the revocation flag again before committing any state.
        loop = asyncio.get_running_loop()
        release = threading.Event()
        done = asyncio.Event()
        original = self.store.post

        def delayed_write(*args, **kwargs):
            loop.call_soon_threadsafe(self.entered.set)
            try:
                if not release.wait(5):
                    raise AssertionError('No cancellation')
                return original(*args, **kwargs)
            finally:
                loop.call_soon_threadsafe(done.set)

        with patch.object(self.store, 'post', delayed_write):
            async with asyncio.timeout(5):
                turn = asyncio.create_task(self.board.once(False))
                await self.entered.wait()
                ticket = await self.foreground('question')
                release.set()
                with self.assertRaises(Busy):
                    await turn
                await done.wait()
                ticket.release()
        self.assert_idle()

    async def test_direct_inference_arrives_during_generation(self):
        self.local.complete.side_effect = self.blocked

        async def occupied(own=0):
            return not self.entered.is_set() or own != 1

        self.local.idle.side_effect = occupied
        async with asyncio.timeout(5):
            with self.assertRaises(Busy):
                await self.board.once(False)
        self.local.idle.assert_awaited_with(own=1)
        self.assert_idle()

    async def test_zero_cooldown_and_admin_interrupt_on_next_turn(self):
        choices = iter([plan('new'), DRAFT])

        async def two_turns(*args):
            answer = next(choices, None)
            if answer:
                return answer
            await self.blocked()

        self.local.complete.side_effect = two_turns
        with patch('open_webui.bbs.runtime.shutil.disk_usage', return_value=SimpleNamespace(free=2**31)):
            await self.board.start()
            self.assertFalse((await self.board.status())['enabled'])
            self.local.complete.assert_not_awaited()
            async with asyncio.timeout(5):
                await self.board.configure(enabled=True, web=False, interval=0)
                await self.entered.wait()
                self.assertTrue((await self.board.status())['active'])
                await self.board.configure(enabled=False, web=False, interval=30)
                await self.queue.idle.wait()
            self.assertEqual(self.local.complete.await_count, 3)
            self.local.embed.assert_awaited_once_with('観測\n時は流れる？')
            self.web.policy.assert_not_awaited()
            self.assertEqual(self.store.settings(), dict(enabled=False, web=False, interval=30))
            self.assertFalse(self.board.worker.done())
            self.assert_idle(posts=1)

    async def test_pause_disk_model_mismatch_and_service_failure(self):
        async def try_enable():
            await self.board.configure(enabled=True, web=True, interval=0)
            async with asyncio.timeout(5):
                while not self.board.last_error:
                    await asyncio.sleep(0.01)
            return self.board.last_error

        disk = SimpleNamespace(free=2**31)
        with patch('open_webui.bbs.runtime.shutil.disk_usage', return_value=disk):
            self.board.pause_file.touch()
            await self.board.start()
            self.assertIn('休止', await try_enable())
            self.board.pause_file.unlink()
            disk.free = 0
            self.assertIn('休止', await try_enable())
            self.local.matches.assert_not_awaited()
            disk.free = 2**31
            self.local.matches.return_value = False
            self.assertIn('並列', await try_enable())
            self.local.matches.assert_awaited_with(2)
            self.local.complete.assert_not_awaited()
            self.local.matches.return_value = True
            self.local.complete.side_effect = RuntimeError('SENSITIVE_ENDPOINT')
            self.assertNotIn('SENSITIVE_ENDPOINT', await try_enable())
            self.local.complete.assert_awaited_once()
            await self.board.configure(enabled=False, web=False, interval=0)
            self.assertFalse((await self.board.status())['last_error'])
            self.assert_idle()

    async def test_manual_posts_and_search_work_while_generating_chat(self):
        ticket = await self.foreground('question')
        await self.board.publish(thread_id=None, **DRAFT)
        self.assertEqual(len(await self.board.search('流れる', False)), 1)
        self.assertEqual(len(await self.board.search('流れ', True)), 1)
        self.local.embed.assert_awaited_with('流れ', query=True)
        self.local.idle.assert_not_awaited()
        self.local.complete.assert_not_awaited()
        self.web.policy.assert_not_awaited()
        self.assertEqual(self.store.context(1)['memory'], [])
        ticket.release()
        self.assert_idle(posts=1)

    async def test_web_permission_is_separate_and_no_internal_error_or_memory_sent(self):
        self.store.post(None, '観測', '', 'BOARD_SAMPLE', EMBEDDING, 1)
        self.local.complete.side_effect = [plan('web', query='時差')]
        self.web.policy.return_value = False
        with self.assertRaises(ValueError):
            await self.board.once(True)
        self.web.lookup.assert_not_awaited()
        self.web.policy.return_value = True
        self.web.lookup.side_effect = RuntimeError('SENSITIVE_PROVIDER')
        self.local.complete.side_effect = [
            plan('activity'),
            plan('search', query='観測'),
            plan('semantic', query='時計'),
            plan('web', query='時差'),
            plan('skip'),
        ]
        self.assertIsNone(await self.board.once(True))
        self.web.lookup.assert_awaited_once_with('時差', 'web')
        self.local.embed.assert_awaited_once_with('時計', query=True)
        messages = self.local.complete.await_args.args[0]
        self.assertIn('BOARD_SAMPLE', str(messages))
        self.assertIn('取得できません', str(messages))
        self.assertNotRegex(str(messages), r'SENSITIVE_PROVIDER|vector_bytes|db_bytes|resident_id')
        self.assert_idle(posts=1)

    async def test_slow_watchdog_does_not_hold_second_foreground_slot(self):
        probing = asyncio.Event()
        cancelled = asyncio.Event()
        self.local.complete.side_effect = self.blocked

        async def slow_probe(own=0):
            if own:
                probing.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            return True

        self.local.idle.side_effect = slow_probe
        turn = asyncio.create_task(self.board.once(False))
        try:
            async with asyncio.timeout(3):
                await probing.wait()
                first = await self.foreground('first')
                second = await self.foreground('second')
                self.assertTrue(cancelled.is_set())
                first.release()
                second.release()
                with self.assertRaises(Busy):
                    await turn
        finally:
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
        self.assert_idle()

    async def test_moderation_excludes_readers_of_old_snapshot(self):
        self.local.complete.side_effect = self.blocked
        release = threading.Event()
        entered = threading.Event()

        def moderate(item):
            entered.set()
            release.wait(4)

        async with asyncio.timeout(5):
            turn = asyncio.create_task(self.board.once(False))
            await self.entered.wait()
            task = asyncio.create_task(self.board.moderate(moderate, 1))
            try:
                await asyncio.to_thread(entered.wait, 2)
                with self.assertRaises(Busy):
                    await turn
                with self.assertRaises(Busy):
                    await self.board.once(False)
                self.local.complete.assert_awaited_once()
            finally:
                release.set()
                await task
            self.assert_idle()

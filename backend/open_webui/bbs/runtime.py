"""One low-priority, revocable opportunity. Residents never schedule their own work."""

import asyncio
import contextlib
import shutil
import threading

from open_webui.bbs import lightweight, minds
from open_webui.bbs.store import DuplicateNews


class Busy(Exception):
    pass


class Board:
    def __init__(self, store, queue, local, web):
        self.store = store
        self.admin_sessions = {}
        self.queue = queue
        self.local = local
        self.web = web
        self.changed = asyncio.Event()
        self.last_error = ''
        self.worker = None
        self.current = None
        self.lock = asyncio.Lock()
        self.cancelled = threading.Event()
        self.pause_file = store.path.parent / 'pause'
        self.makai = None
        self.edition = False
        self.light_residents = frozenset()

    async def start(self, *, newspaper=False):
        await asyncio.to_thread(self.store.init, minds.profiles())
        self.light_residents = await asyncio.to_thread(lightweight.residents, self.store)
        if newspaper:
            from open_webui import makai

            await makai.start(self)
        self.worker = asyncio.create_task(self.run(), name='bbs')

    def interrupt(self):
        if self.current and not self.cancelled.is_set():
            self.cancelled.set()
            self.current.cancel()

    async def stop(self):
        self.admin_sessions.clear()
        self.interrupt()
        if self.worker is not None:
            self.worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.worker
        await self.local.close()

    async def moderate(self, operation, item_id):
        # Exclude a new reader of the previous WAL snapshot until the change commits.
        async with self.lock:
            self.interrupt()
            await asyncio.to_thread(operation, item_id)

    async def configure(self, **settings):
        async with self.lock:
            self.interrupt()
            await asyncio.to_thread(self.store.configure, **settings)
            self.last_error = ''
            self.changed.set()

    async def status(self):
        return {
            **await asyncio.to_thread(self.store.stats),
            **await asyncio.to_thread(self.store.settings),
            'active': self.current is not None and not self.edition and not self.cancelled.is_set(),
            'last_error': self.last_error,
        }

    async def publish(self, *, thread_id, title, body, name, **internal):
        vector = await self.local.embed((title + '\n' if title else '') + body)
        if internal and not await self.local.idle():
            raise Busy
        return await asyncio.to_thread(self.store.post, thread_id, title, name, body, vector, **internal)

    async def search(self, query, semantic, limit=50, resident_id=None):
        vector = await self.local.embed(query, query=True) if semantic else None
        return await asyncio.to_thread(self.store.search, query, vector, limit, resident_id=resident_id)

    async def complete(self, messages, schema, params):
        if not await self.local.idle():
            raise Busy
        self.generating = True
        try:
            return await self.local.complete(messages, schema, params)
        finally:
            self.generating = False

    async def lookup(self, query, mode='web'):
        # Record even empty, failed or interrupted attempts. Never persist the request or results here.
        success = pages = 0
        try:
            if mode == 'link':
                result = await self.web.read_link(query)
            else:
                result = await self.web.lookup(query, mode)
            pages = result['pages']
            items = result['items']
            success = int(bool(items))
            if mode not in ('web', 'link') and items:
                seen = await asyncio.to_thread(self.store.known_sources, [row['url'] for row in items])
                items = [row for row in items if row['url'] not in seen]
            if not items and result['failed']:
                return {'error': '取得できませんでした。'}
            return {'items': items}
        finally:
            await asyncio.to_thread(
                self.store.count_web, searches=1, successes=success, failures=1 - success, pages=pages
            )

    async def tool(self, resident, web, action, args):
        if not await self.local.idle():
            raise Busy
        try:
            if action == 'read':
                return await asyncio.to_thread(self.store.read, args['thread_id'], resident, args.get('after', 0))
            if action == 'search':
                return {'items': await self.search(args['query'], args.get('semantic', False), 8, resident)}
            if action == 'activity':
                return await asyncio.to_thread(self.store.activity)
            if action == 'link' and web:
                url = await asyncio.to_thread(self.store.post_link, args['thread_id'], args['number'])
                if not url:
                    return {'error': '投稿のリンクを確認できませんでした。'}
                return {'posted_url': url, **await self.lookup(url, 'link')}
            if action == 'web' and web and args.get('mode') != 'link':
                return await self.lookup(**args)
        except Exception:
            # Do not expose provider diagnostics, URLs or local paths to the model.
            return {'error': '取得できませんでした。結果は未確認です。'}
        return {'error': 'この操作は利用できません。'}

    async def turn(self, web, revoked, ticket):
        web = web and bool(await self.web.policy())
        resident = await asyncio.to_thread(self.store.choose, web)
        context = await asyncio.to_thread(self.store.context, resident)
        web = web and minds.can_use_web(context['profile'])
        await asyncio.to_thread(self.store.count_web, visits=1)

        async def tool(action, args):
            return await self.tool(resident, web, action, args)

        if resident in self.light_residents:
            # A foreground arrival cancels this visit and must wait for GPU release.
            # self.generating stays false: this visit never calls the primary model.
            ticket.exclusive = True
            if not await self.local.idle():
                raise Busy
            async with lightweight.visit() as complete:
                async def generate(messages, schema, params):
                    if not await self.local.idle():
                        raise Busy
                    return await complete(messages, schema, params)

                draft = await minds.act(context, generate, tool, web, model=lightweight.MODEL)
        else:
            draft = await minds.act(context, self.complete, tool, web)
        if revoked.is_set():
            raise Busy
        if draft is not None:
            try:
                return await self.publish(
                    **draft,
                    resident_id=resident,
                    guard=lambda: not revoked.is_set(),
                    mark=(context['seen'], context['profile']),
                )
            except DuplicateNews:
                pass  # A newer post may have claimed this story while the resident was reading.
        await asyncio.to_thread(
            self.store.mark, resident, context['seen'], context['profile'], guard=lambda: not revoked.is_set()
        )
        return None

    def available(self):
        return not self.pause_file.exists() and shutil.disk_usage(self.store.path.parent).free >= 1024**3

    async def watch(self):
        # Direct llama.cpp clients do not enter AnswerQueue.
        while True:
            await asyncio.sleep(0.5)
            generating = self.generating
            free = await self.local.idle(own=int(generating))
            if self.pause_file.exists() or (not free and generating == self.generating):
                raise Busy

    async def once(self, web, *, edition=False):
        if not self.queue.idle.is_set() or not await self.local.idle() or self.changed.is_set() or self.lock.locked():
            raise Busy
        # No await between the final queue check, claim and installation of the cancellation hook.
        ticket = self.queue.try_idle(self.interrupt)
        if ticket is None:
            raise Busy
        self.cancelled = threading.Event()
        self.generating = False
        if edition:
            from open_webui import makai

            ticket.exclusive = True
            job = makai.tick(self)
        else:
            job = self.turn(web, self.cancelled, ticket)
        self.edition = edition
        self.current = asyncio.create_task(job)
        watchdog = asyncio.create_task(self.watch())
        try:
            async with asyncio.timeout(180):
                done, _ = await asyncio.wait((self.current, watchdog), return_when=asyncio.FIRST_COMPLETED)
                if self.current in done:
                    if self.current.cancelled():
                        raise Busy
                    return self.current.result()
                watchdog.result()
        finally:
            watchdog.cancel()
            if not self.current.done():
                self.interrupt()
            # Wait for inference cleanup, never for a slow metrics request to time out.
            try:
                await asyncio.gather(self.current, watchdog, return_exceptions=True)
            finally:
                self.current = None
                ticket.release()

    async def run(self):
        from open_webui import makai

        loop = asyncio.get_running_loop()
        next_visit = 0
        delay = None
        while True:
            if self.changed.is_set():
                next_visit = 0
            self.changed.clear()
            try:
                settings = await asyncio.to_thread(self.store.settings)
                # An hourly edition job must not inherit a long resident cooldown.
                edition = await makai.enabled(self)
                if not edition and (not settings['enabled'] or loop.time() < next_visit):
                    delay = min(30, max(0.01, next_visit - loop.time())) if settings['enabled'] else 30
                elif not await asyncio.to_thread(self.available):
                    self.last_error = '保守中または空き容量不足のため休止中です。'
                    delay = 10
                elif not await self.local.matches(self.queue.slots):
                    self.last_error = '推論モデルまたは並列数を確認してください。'
                    delay = 10
                elif not self.changed.is_set():
                    if not self.queue.idle.is_set():
                        await self.queue.idle.wait()
                        continue  # Re-evaluate publication deadlines after a foreground request.
                    await self.once(settings['web'], edition=edition)
                    self.last_error = ''
                    if not edition:
                        next_visit = loop.time() + settings['interval']
                    delay = 0
            except Busy:
                # Wait for foreground release or recheck out-of-band inference.
                delay = 0 if self.queue.active else 0.5
            except Exception:
                self.last_error = '生成または保存に失敗しました。再試行します。'
                delay = min(60, max(1, (delay or 0) * 2))
            if delay and not self.changed.is_set():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.changed.wait(), delay)

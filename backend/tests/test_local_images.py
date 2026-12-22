"""No production model/DB. Confirm PNG custody, admission, interruption and fail-closed access."""

import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from open_webui.routers import vault
from open_webui.utils import local_images as images
from open_webui.utils.answer_queue import AnswerQueue
from PIL import Image
from pydantic import ValidationError


class LocalImageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.queue = AnswerQueue(2)
        self.enterContext(patch.object(images, 'answers', self.queue))
        self.enterContext(patch.object(images, 'models', return_value=['flux']))
        self.grants = self.enterContext(patch.object(vault, 'has_permission', return_value=True))
        self.enterContext(patch.object(vault.Config, 'get', return_value={}))
        self.proof = self.enterContext(patch.object(vault, 'authorize'))
        self.user = SimpleNamespace(id='member', role='user', encrypted_storage=False)
        self.db = AsyncMock()
        self.request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
        self.form = vault.LocalImageForm(model='auto', prompt='青い鳥', size=512)

    async def post(self):
        return await vault.generate_local_image(self.form, self.request, self.user, self.db)

    async def test_access_proof_and_private_png(self):
        with patch.object(images, 'generate', return_value=('flux', b'png')) as generate:
            for encrypted in (False, True):
                self.user.encrypted_storage = encrypted
                for denied in ('features.image_generation', 'chat.file_upload'):
                    self.grants.side_effect = lambda uid, perm, cfg: perm != denied
                    self.assertEqual((await vault.image_options(self.user))['models'], [])
                    with self.assertRaises(HTTPException) as exc:
                        await self.post()
                    self.assertEqual(exc.exception.status_code, 403)
            self.grants.side_effect = None
            with self.assertRaises(HTTPException) as exc:
                await self.post()
            self.assertEqual(exc.exception.status_code, 403)
            generate.assert_not_awaited()
            self.form.proof = 'b' * 64
            self.proof.side_effect = HTTPException(403)
            with self.assertRaises(HTTPException):
                await self.post()
            generate.assert_not_awaited()
            self.proof.side_effect = None
            response = await self.post()
            self.assertEqual(self.proof.await_args.args[1], self.user.id)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.headers['x-image-model'], 'flux')
            self.assertEqual(response.body, b'png')
            self.assertNotIn(self.form.proof, str(generate.await_args))
            self.user.encrypted_storage = False
            self.assertEqual((await self.post()).body, b'png')
            self.form.model = 'z-image'
            with self.assertRaises(HTTPException) as exc:
                await self.post()
            self.assertEqual(exc.exception.status_code, 503)

    async def test_anima_requires_explicit_personal_selection(self):
        with (
            patch.object(images, 'models', return_value=['flux', 'anima']),
            patch.object(images, 'describe', return_value=('flux', 'bird')) as plan,
            patch.object(images, 'render', return_value=b'png'),
        ):
            self.assertEqual((await vault.image_options(self.user))['models'], ['flux'])
            self.form.model = 'anima'
            with self.assertRaises(HTTPException) as exc:
                await self.post()
            self.assertEqual(exc.exception.status_code, 403)
            plan.assert_not_awaited()
            self.user.role = 'admin'
            self.assertEqual((await vault.image_options(self.user))['models'], ['flux', 'anima'])
            self.form.model = 'auto'
            await self.post()
            self.assertEqual(plan.await_args.args[-1], ['flux'])
            self.form.model = 'anima'
            plan.return_value = ('anima', 'bird')
            self.assertEqual((await self.post()).headers['x-image-model'], 'anima')

    def test_only_fixed_choices(self):
        for fields in ({'size': 9999}, {'prompt': 'x' * 2001}, {'model': '../../foo'}, {'tool': 'read'}):
            with self.assertRaises(ValidationError):
                vault.LocalImageForm(**{**self.form.model_dump(), **fields})

    async def test_fifo_waits_for_both_slots(self):
        first = await self.queue.enter('chat')
        job = asyncio.create_task(self.queue.enter('art', exclusive=True))
        after = asyncio.create_task(self.queue.enter('chat2'))
        await asyncio.sleep(0)
        self.assertFalse(job.done() or after.done())
        first.release()
        image = await asyncio.wait_for(job, 1)
        self.assertFalse(after.done())
        self.assertIsNone(self.queue.try_idle(lambda: None))
        image.release()
        (await asyncio.wait_for(after, 1)).release()
        self.assertTrue(self.queue.idle.is_set())

    async def test_disconnect_kills_render_and_yields(self):
        rendering = asyncio.Event()
        stopped = asyncio.Event()

        async def run(*args):
            rendering.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        with patch.object(images, 'describe', return_value=('flux', 'blue bird')), patch.object(images, 'render', run):
            job = asyncio.create_task(self.post())
            await asyncio.wait_for(rendering.wait(), 1)
            self.request.is_disconnected.return_value = True
            with self.assertRaises(HTTPException) as exc:
                await asyncio.wait_for(job, 2)
            self.assertEqual(exc.exception.status_code, 499)
            self.assertTrue(stopped.is_set())
            self.assertTrue(self.queue.idle.is_set())

    async def test_failures_dont_publish_sensitive_data(self):
        with patch.object(images, 'describe', side_effect=RuntimeError('sensitive text')):
            with self.assertRaises(HTTPException) as exc:
                await self.post()
            self.assertEqual(exc.exception.status_code, 503)
            self.assertNotIn('sensitive', exc.exception.detail)
        with patch.object(images.sampler, 'snapshot', return_value={}), patch.object(images, '_generate') as run:
            with self.assertRaises(RuntimeError):
                await images.render('flux', 'cloud', 512)
            run.assert_not_called()

    @unittest.skipUnless(hasattr(os, 'memfd_create') and Path('/dev/shm').is_dir(), 'Linux memory files')
    async def test_no_prompt_in_argv_env_or_png_and_reap_on_cancel(self):
        proc = SimpleNamespace(returncode=None, kill=Mock())

        async def start(*args, **kwargs):
            self.assertNotIn('sensitive', str((args, kwargs)))
            self.assertEqual(Path(args[args.index('--prompt-file') + 1]).read_text(), 'sensitive')
            buffer = io.BytesIO()
            Image.new('RGB', (512, 512), 'blue').save(buffer, 'PNG')
            Path(args[args.index('--output') + 1]).write_bytes(buffer.getvalue())
            self.assertIn('--disable-image-metadata', args)
            return proc

        with tempfile.TemporaryDirectory() as folder, patch.object(asyncio, 'create_subprocess_exec', start):
            proc.wait = AsyncMock(return_value=0)
            proc.returncode = 0
            png = await images._generate(Path(folder), 'flux', 'sensitive', 512)
            self.assertTrue(png.startswith(b'\x89PNG'))
            proc.returncode = None
            proc.wait = AsyncMock(side_effect=[asyncio.CancelledError, -9])
            with self.assertRaises(asyncio.CancelledError):
                await images._generate(Path(folder), 'flux', 'sensitive', 512)
            proc.kill.assert_called_once()
            self.assertEqual(proc.wait.await_count, 2)

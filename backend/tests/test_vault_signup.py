"""Local signup and approval must not depend on the default provisioning role or MFA."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from open_webui.models.auth_sessions import session_deadline
from open_webui.models.auths import AddUserForm, SessionUserResponse, SigninForm, SignupForm
from open_webui.models.users import UpdateProfileForm, UserUpdateForm
from open_webui.routers import auths
from open_webui.utils import auth, mfa, sessions
from pydantic import ValidationError


class ApprovalTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fields = dict(name='Applicant', username='Applicant', password='example-password')
        self.user = SimpleNamespace(id='applicant', role='pending', email='applicant@chat.lan', archived_at=None)
        self.settings = {'ui.enable_signup': True, 'ui.enable_login_form': True, 'ui.default_user_role': 'admin'}
        self.insert = AsyncMock(return_value=self.user)
        self.issue = AsyncMock(return_value={'token': 'approved'})
        self.promote = AsyncMock()
        self.exists = AsyncMock(return_value=True)
        self.lookup = AsyncMock(return_value=None)
        for ctx in (
            patch.object(auths, 'WEBUI_AUTH', True),
            patch.object(auths.Config, 'get', AsyncMock(side_effect=self.settings.get)),
            patch.object(auths.Config, 'upsert', AsyncMock()),
            patch.object(auths.Users, 'has_users', self.exists),
            patch.object(auths.Users, 'get_user_by_email', AsyncMock(return_value=None)),
            patch.object(auths.Users, 'get_user_by_id', self.lookup),
            patch.object(auths.Users, 'get_num_users', AsyncMock(return_value=1)),
            patch.object(auths.Users, 'update_user_role_by_id', self.promote),
            patch.object(auths.Auths, 'insert_new_auth', self.insert),
            patch.object(auths, 'publish_event', AsyncMock()),
            patch.object(auths, 'apply_default_group_assignment', AsyncMock()),
            patch.object(auths, 'get_password_hash', AsyncMock(return_value='hashed')),
            patch.object(auths, 'validate_password'),
            patch.object(mfa, 'get_auth', AsyncMock(return_value=SimpleNamespace(session_stamp='s', password='hash'))),
            patch.object(mfa, 'get_mfa_config', AsyncMock(return_value=SimpleNamespace(ENABLE_MFA=False))),
            patch.object(mfa, 'is_mfa_required', return_value=False),
            patch.object(auth, 'create_session_response', self.issue),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_local_identity(self):
        for username in ('a.1', 'A_B-.' + '8' * 27):
            form = SignupForm(**{**self.fields, 'username': username, 'name': '山' * 64})
            self.assertEqual(form.email, username.lower() + '@chat.lan')
            self.assertEqual(SigninForm(username=username, password='x').email, form.email)
            self.assertEqual(SigninForm(email=form.email, password='x').email, form.email)
            self.assertEqual(SigninForm(email=f' {form.email} ', password='x').email, form.email)
            self.assertEqual(UserUpdateForm(username=username).email, form.email)
        for username in ('', 'ab', 'a' * 33, '名前です', 'ab c', 'a@example.com', 'a!bc', 'abc\n'):
            with self.subTest(username=username), self.assertRaises(ValidationError):
                SignupForm(**{**self.fields, 'username': username})
            with self.assertRaises(ValidationError):
                UserUpdateForm(username=username)
        for name in ('', ' ', '山' * 65):
            with self.assertRaises(ValidationError):
                SignupForm(**{**self.fields, 'name': name})
            with self.assertRaises(ValidationError):
                UpdateProfileForm(name=name, profile_image_url='/user.png')
        profile = UpdateProfileForm(name='表示名', username='other', profile_image_url='/user.png')
        self.assertNotIn('username', profile.model_dump())

    async def test_password_limits(self):
        with (
            patch.object(auth, 'PASSWORD_HASH_ALGORITHM', 'argon2'),
            patch.object(auth, 'ENABLE_PASSWORD_VALIDATION', False),
        ):
            for password in ('!', '!@#$%^&*' * 16, 'あ' * 255 + '🔑'):
                self.assertTrue(auth.validate_password(password))
                hashed = await auth.get_password_hash(password)
                self.assertTrue(hashed.startswith('$argon2id$'))
                self.assertTrue(await auth.verify_password(password, hashed))
                self.assertFalse(await auth.verify_password(password[:-1] + 'x', hashed))
            for password in ('', 'x' * 257):
                with self.assertRaises(ValueError):
                    auth.validate_password(password)
        with patch.object(auth, 'PASSWORD_HASH_ALGORITHM', 'bcrypt'):
            legacy = await auth.get_password_hash('a' * 72)
        self.assertTrue(await auth.verify_password('a' * 72, legacy))
        self.assertFalse(await auth.verify_password('a' * 73, legacy))

    def test_no_self_assigned_privileges(self):
        for extra in [
            {'email': 'other@example.com'},
            {'role': 'admin'},
            {'role': 'user'},
            {'approved': True},
            {'active': True},
            {'encrypted_storage': 'false'},
        ]:
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                SignupForm(**self.fields, **extra)
        self.assertTrue(SignupForm(**self.fields).encrypted_storage)
        self.assertFalse(AddUserForm(**self.fields, role='user').encrypted_storage)

    async def submit(self, **values):
        return await auths.signup(SimpleNamespace(), Response(), SignupForm(**self.fields, **values), AsyncMock())

    async def test_approval_required_for_either_choice(self):
        for encrypted in (True, False):
            self.assertEqual(await self.submit(encrypted_storage=encrypted), {'next_step': 'pending'})
            args = self.insert.await_args.kwargs
            self.assertEqual(args['role'], 'pending')
            self.assertIs(args['encrypted_storage'], encrypted)
        self.promote.assert_not_awaited()
        self.issue.assert_not_awaited()

    async def test_switch_still_disables_registration(self):
        self.settings['ui.enable_signup'] = False
        with self.assertRaises(HTTPException) as exc:
            await self.submit()
        self.assertEqual(exc.exception.status_code, 403)
        self.insert.assert_not_awaited()

    async def test_first_admin_preserves_bootstrap(self):
        self.exists.return_value = False
        self.lookup.return_value = SimpleNamespace(id='initial', role='admin', email='applicant@chat.lan', archived_at=None)
        self.settings['ui.enable_signup'] = False
        self.assertIn('token', await self.submit())
        self.assertFalse(self.insert.await_args.kwargs['encrypted_storage'])
        self.promote.assert_awaited_once()

    async def test_pending_signin_does_not_issue_token(self):
        for enabled in (True, False):
            with patch.object(mfa, 'get_mfa_config', AsyncMock(return_value=SimpleNamespace(ENABLE_MFA=enabled))):
                result = await auth.create_signin_response(SimpleNamespace(), self.user)
                self.assertEqual(result, {'next_step': 'pending'})
        self.issue.assert_not_awaited()
        self.user.role = 'user'
        self.assertIn('token', await auth.create_signin_response(SimpleNamespace(), self.user))

    async def test_archived_account_cannot_sign_in(self):
        self.user.role = 'admin'
        self.user.archived_at = 123
        with self.assertRaises(HTTPException) as exc:
            await auth.create_signin_response(SimpleNamespace(), self.user)
        self.assertEqual(exc.exception.status_code, 403)
        self.issue.assert_not_awaited()


class BrowserSessionTests(IsolatedAsyncioTestCase):
    async def test_browser_sign_in_keeps_storage_mode_and_credentials_in_cookies(self):
        credential = SimpleNamespace(session_stamp='example')
        for encrypted in (False, True):
            request = Request({
                'type': 'http', 'method': 'POST', 'path': '/api/v1/auths/signin', 'scheme': 'https',
                'server': ('example.test', 443), 'headers': [(b'sec-fetch-site', b'same-origin')],
            })
            response = Response()
            user = SimpleNamespace(
                id='test', name='Example', email='example@chat.lan', role='user', encrypted_storage=encrypted
            )
            with (
                patch.object(mfa, 'get_auth', AsyncMock(return_value=credential)),
                patch.object(mfa, 'get_mfa_config', AsyncMock()),
                patch.object(mfa, 'is_mfa_required', return_value=False),
                patch.object(auth.Config, 'get', AsyncMock(return_value={})),
                patch.object(sessions.time, 'time', return_value=100),
                patch('open_webui.utils.access_control.get_permissions', AsyncMock(return_value={})),
                patch('open_webui.events.publish_event', AsyncMock()),
                patch.object(sessions, 'start_session', AsyncMock(return_value={
                    'token': None, 'expires_at': 123, 'refresh_token': 'example', 'refresh_expires_at': 123,
                })) as start,
            ):
                result = await auth.create_session_response(request, user, response=response, auth=credential)
            self.assertTrue(start.await_args.kwargs['browser'])
            self.assertTrue(start.await_args.kwargs['renewable'])
            self.assertNotIn('token', result)
            self.assertNotIn('refresh_token', result)
            self.assertIs(SessionUserResponse.model_validate(result).encrypted_storage, encrypted)
            cookie = next(c for c in response.headers.getlist('set-cookie') if c.startswith('refresh_token='))
            self.assertIn('HttpOnly', cookie)
            self.assertIn('Secure', cookie)

    async def test_four_weeks_without_idle_expiry(self):
        with (
            patch.object(auth.Config, 'get', AsyncMock(return_value='4w')) as get,
            patch.object(sessions.time, 'time', return_value=1000),
        ):
            expiry = await sessions.session_expiry(browser=True)
        get.assert_awaited_once_with('auth.jwt_expiry')
        self.assertEqual(expiry, 1000 + 28 * 86400)
        row = SimpleNamespace(expires_at=expiry, updated_at=1000, data={'type': 'browser'})
        self.assertEqual(session_deadline(row), expiry)

    async def test_machine_cannot_manage_vault_limits_as_its_owner(self):
        from open_webui.routers import vault

        app = FastAPI()
        app.include_router(vault.router)

        async def machine(request: Request):
            request.state.auth_type = 'tunnel'
            return SimpleNamespace(role='admin')

        app.dependency_overrides[auth.get_current_user] = machine
        with patch.object(vault.Config, 'upsert', AsyncMock()) as write:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://example.test') as c:
                self.assertEqual((await c.get('/limits/schema')).status_code, 403)
                self.assertEqual((await c.put('/limits', json={})).status_code, 403)
            write.assert_not_awaited()

    async def test_vault_requires_human_session(self):
        user = SimpleNamespace(id='encrypted')
        for kind, claims in (
            ('api_key', {}), ('tunnel', {}), ('jwt', {'typ': 'automation'}), ('jwt', {'typ': 'subagent'}),
            ('jwt', {}), ('jwt', {'typ': 'session'}),
        ):
            request = SimpleNamespace(state=SimpleNamespace(auth_type=kind, claims=claims))
            with self.assertRaises(HTTPException) as exc:
                await auth.get_human_user(request, user)
            self.assertEqual(exc.exception.status_code, 403)
        request = SimpleNamespace(state=SimpleNamespace(auth_type='jwt', claims={'typ': 'session', 'sid': 'sample'}))
        self.assertIs(await auth.get_human_user(request, user), user)

    def test_encrypted_accounts_must_use_vault_paths(self):
        request = SimpleNamespace(method='POST', scope={})
        for role in ('admin', 'user'):
            user = SimpleNamespace(role=role, encrypted_storage=True)
            for route in ('vault/status', 'auths/sessions/refresh/browser', 'users/user/settings/update'):
                request.scope['path'] = f'/api/v1/{route}'
                auth.check_storage_route(request, user)
            for route in (
                'chat/completions', 'chats/new', 'files/', 'messages', 'system_model/title/completions',
                'canvases/create', 'artifacts/create',
            ):
                request.scope['path'] = f'/api/v1/{route}'
                with self.subTest(role=role, route=route):
                    with self.assertRaises(HTTPException) as exc:
                        auth.check_storage_route(request, user)
                    self.assertEqual(exc.exception.status_code, 403)
                    auth.check_storage_route(request, SimpleNamespace(role=role, encrypted_storage=False))

    async def test_machine_requests_respect_storage_mode(self):
        user = SimpleNamespace(id='test', role='user', archived_at=None, encrypted_storage=True)
        request = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/files/'})
        request.state.tunnel = {'user_id': user.id}
        with (
            patch.object(auth.Auths, 'get_auth_user_session', AsyncMock(return_value=(object(), user, None))),
            patch.object(auth.Config, 'get_many', AsyncMock(return_value={})),
            patch.object(auth, 'check_api_key_endpoint'),
        ):
            with self.assertRaises(HTTPException) as exc:
                await auth.get_current_user(request, Response(), None)
            self.assertEqual(exc.exception.status_code, 403)
            user.encrypted_storage = False
            self.assertIs(await auth.get_current_user(request, Response(), None), user)

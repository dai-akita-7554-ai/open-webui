"""Local signup and approval must not depend on the default provisioning role or MFA."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Response
from open_webui.models.auths import AddUserForm, SignupForm
from open_webui.routers import auths
from open_webui.utils import auth, mfa
from pydantic import ValidationError


class ApprovalTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fields = dict(name='Applicant', email='applicant@example.com', password='example-password')
        self.user = SimpleNamespace(id='applicant', role='pending', email=self.fields['email'])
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

    def test_no_self_assigned_privileges(self):
        for extra in [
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
        self.lookup.return_value = SimpleNamespace(id='initial', role='admin', email=self.fields['email'])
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

# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import runtime
from tools.install_skill import InstallError


class RuntimeTests(unittest.TestCase):
    def test_unsupported_python_without_project_environment_fails_helpfully(self):
        with tempfile.TemporaryDirectory() as temporary:
            for version in ((3, 9, 6), (3, 10, 0), (3, 11, 0), (3, 13, 0), (4, 0, 0)):
                with self.subTest(version=version), patch.object(sys, 'version_info', version):
                    with self.assertRaisesRegex(InstallError, 'Python 3.12 required; create .venv'):
                        runtime.interpreter(Path(temporary))

    def test_supported_patch_versions_allow_path_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            for version in ((3, 12, 0), (3, 12, 15), (3, 12, 99)):
                with self.subTest(version=version), patch.object(sys, 'version_info', version):
                    self.assertEqual(runtime.interpreter(Path(temporary)), Path(sys.executable))

    def test_selected_environment_rejects_unsupported_minor_versions(self):
        with patch.object(runtime, 'interpreter', return_value=Path(sys.executable)), \
                patch.object(os, 'execv') as execute:
            for version in ((3, 11, 0), (3, 13, 0)):
                with self.subTest(version=version), patch.object(sys, 'version_info', version):
                    with self.assertRaisesRegex(SystemExit, 'Python 3.12 required; recreate .venv'):
                        runtime.bootstrap(Path('/fictional-checkout'), ['--help'])
            execute.assert_not_called()

    def test_selected_supported_environment_continues_without_reexecution(self):
        with patch.object(runtime, 'interpreter', return_value=Path(sys.executable)), \
                patch.object(sys, 'version_info', (3, 12, 15)), patch.object(os, 'execv') as execute:
            runtime.bootstrap(Path('/fictional-checkout'), ['--help'])
            execute.assert_not_called()

    def test_package_entrypoint_rejects_unsupported_python_before_dispatch(self):
        from budget_tools import cli
        with patch.object(cli, 'build_parser') as parser, patch.object(cli, 'StateStore') as state:
            for version in ((3, 9, 6), (3, 10, 0), (3, 11, 0), (3, 13, 0), (4, 0, 0)):
                with self.subTest(version=version), patch.object(sys, 'version_info', version):
                    with self.assertRaisesRegex(SystemExit, 'Python 3.12 required'):
                        cli.main(['--help'])
            parser.assert_not_called()
            state.assert_not_called()

    def test_runtime_link_to_unverified_storage_rejected_before_probe(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.venv/bin').mkdir(parents=True)
            (root / '.venv/bin/python').symlink_to('/fictional-unverified/python')
            mounts = subprocess.CompletedProcess(['/sbin/mount'], 0,
                'fixture on / (apfs, local)\nfixture on /fictional-unverified (smbfs)\n', '')
            observed = []
            original = Path.lstat
            def tracked(path, *args, **kwargs):
                observed.append(path)
                return original(path, *args, **kwargs)
            with patch('tools.install_skill.subprocess.run', return_value=mounts), patch.object(Path, 'lstat', tracked):
                with self.assertRaisesRegex(InstallError, 'verified local'):
                    runtime.interpreter(root)
            self.assertNotIn(Path('/fictional-unverified'), observed)
            self.assertNotIn(Path('/fictional-unverified/python'), observed)


class KeychainAndCliSetupTests(unittest.TestCase):
    def test_keychain_read_access_token_success_and_error_paths(self):
        from budget_tools import keychain

        ok = subprocess.CompletedProcess(['/usr/bin/security'], 0, '  synthetic-token-value\n', '')
        with patch.object(keychain.subprocess, 'run', return_value=ok) as mocked:
            self.assertEqual(keychain.read_access_token(), 'synthetic-token-value')
        args = mocked.call_args.args[0]
        self.assertEqual(args[0], '/usr/bin/security')
        self.assertIn(keychain.KEYCHAIN_SERVICE, args)
        self.assertIn(keychain.KEYCHAIN_ACCOUNT, args)

        for bad in (
            subprocess.CompletedProcess(['/usr/bin/security'], 44, '', 'not found'),
            subprocess.CompletedProcess(['/usr/bin/security'], 0, '   \n', ''),
        ):
            with self.subTest(returncode=bad.returncode, stdout=bad.stdout):
                with patch.object(keychain.subprocess, 'run', return_value=bad):
                    with self.assertRaises(keychain.KeychainError):
                        keychain.read_access_token()

        with patch.object(keychain.subprocess, 'run', side_effect=OSError('missing binary')):
            with self.assertRaisesRegex(keychain.KeychainError, 'could not be accessed'):
                keychain.read_access_token()

    def test_cli_terms_auth_and_sanitized_key_overflow_errors(self):
        import contextlib
        import io
        import json
        from unittest.mock import MagicMock

        from budget_tools import cli, utils
        from budget_tools.state import StateStore, TERMS_VERSION

        with tempfile.TemporaryDirectory(dir='/private/tmp') as temporary:
            store = StateStore(Path(temporary) / 'state')

            # terms status starts unacknowledged
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main(['terms', 'status'], store=store)
            self.assertEqual(code, 0)
            self.assertEqual(
                json.loads(out.getvalue()),
                {'acknowledged': False, 'terms_version': TERMS_VERSION},
            )

            # Non-TTY acknowledge fails cleanly
            fake_stdin = MagicMock()
            fake_stdin.isatty.return_value = False
            err = io.StringIO()
            with patch.object(sys, 'stdin', fake_stdin), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                code = cli.main(['terms', 'acknowledge'], store=store)
            self.assertEqual(code, 1)
            self.assertIn('interactively', err.getvalue())

            # Wrong confirmation phrase fails cleanly
            fake_stdin.isatty.return_value = True
            err = io.StringIO()
            with patch.object(sys, 'stdin', fake_stdin), patch('builtins.input', return_value='yes'), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                code = cli.main(['terms', 'acknowledge'], store=store)
            self.assertEqual(code, 1)
            self.assertIn('not acknowledged', err.getvalue())

            # Exact confirmation phrase persists acknowledgment
            out = io.StringIO()
            with patch.object(sys, 'stdin', fake_stdin), patch('builtins.input', return_value='I ACKNOWLEDGE'), \
                    contextlib.redirect_stdout(out):
                code = cli.main(['terms', 'acknowledge'], store=store)
            self.assertEqual(code, 0)
            self.assertIn('"acknowledged": true', out.getvalue())

            # auth status calls get_user() once acknowledged
            fake_client = MagicMock()
            fake_client.get_user.return_value = {'id': 'user-1'}
            out = io.StringIO()
            with patch.object(utils, '_client', return_value=fake_client), contextlib.redirect_stdout(out):
                code = cli.main(['auth', 'status'], store=store)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue()), {'authenticated': True})
            fake_client.get_user.assert_called_once()

            # Unexpected KeyError / OverflowError never leak raw key or exception detail to stderr
            for exc, canary in (
                (KeyError('SENSITIVE_KEY_CANARY'), 'SENSITIVE_KEY_CANARY'),
                (OverflowError('OVERFLOW_DETAIL_CANARY'), 'OVERFLOW_DETAIL_CANARY'),
            ):
                with self.subTest(exc=type(exc).__name__):
                    err = io.StringIO()
                    with patch.object(cli, 'cmd_auth', side_effect=exc), contextlib.redirect_stderr(err):
                        code = cli.main(['auth', 'status'], store=store)
                    self.assertEqual(code, 1)
                    self.assertIn('Malformed or out-of-range record data', err.getvalue())
                    self.assertNotIn(canary, err.getvalue())

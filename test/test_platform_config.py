"""Exercise platform registration and credential lookup with no network or hardware."""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import server
from Awomo import config as awomo
from Poke import config as poke


class PlatformConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_poke_default_paths_follow_project_not_working_directory(self):
        project = Path(server.__file__).resolve().parent
        self.assertEqual(poke.PROJECT_TOKEN_FILE, project / '.config/roboapi/dual-model.key')
        self.assertEqual(poke.ACCOUNT_TOKEN_FILE, project.parent / 'roboapi/model-api-key')

    def test_poke_key_precedence_and_missing_explicit_path(self):
        project, account = self.root / 'project', self.root / 'account'
        with patch.object(poke, 'PROJECT_TOKEN_FILE', project), patch.object(poke, 'ACCOUNT_TOKEN_FILE', account):
            account.write_text('account-key\n')
            self.assertEqual(poke.api_key(), 'account-key')
            project.write_text('project-key')
            self.assertEqual(poke.api_key(), 'project-key')
            os.environ['PLATFORM_TOKEN_FILE'] = str(account)
            self.assertEqual(poke.api_key(), 'account-key')
            os.environ['PLATFORM_TOKEN_FILE'] = str(self.root / 'missing')
            with self.assertRaisesRegex(RuntimeError, 'PLATFORM_TOKEN_FILE'):
                poke.api_key()
            os.environ['PLATFORM_API_KEY'] = 'env-key'
            self.assertEqual(poke.api_key(), 'env-key')

    def test_awomo_key_precedence_and_isolation(self):
        default, override = self.root / 'default', self.root / 'override'
        os.environ['PLATFORM_API_KEY'] = 'other-platform'
        with patch.object(awomo, 'DEFAULT_TOKEN_FILE', default):
            with self.assertRaisesRegex(RuntimeError, 'Awomo/setup_awomo.py'):
                awomo.api_key()
            default.write_text('default-key\n')
            self.assertEqual(awomo.api_key(), 'default-key')
            override.write_text('override-key')
            os.environ['AWOMO_TOKEN_FILE'] = str(override)
            self.assertEqual(awomo.api_key(), 'override-key')
            os.environ['AWOMO_API_KEY'] = 'env-key'
            self.assertEqual(awomo.api_key(), 'env-key')

    def test_server_registers_both_platforms_without_opening_sessions(self):
        with (patch.object(sys, 'argv', ['server.py']), patch.object(server, 'ThreadingHTTPServer'),
              patch.object(server, 'Hardware'), patch.object(server.robot, 'load_config'),
              patch.object(server, 'Workbench') as workbench, patch.object(server, 'signal'),
              patch.object(server, 'logging'), patch('builtins.print')):
            server.main()
        providers = workbench.call_args.args[0]
        self.assertEqual(set(providers), {'awomo', 'pokebot'})
        self.assertIsInstance(providers['awomo'], server.AwomoProvider)
        self.assertIsInstance(providers['pokebot'], server.PokeBotProvider)
        self.assertEqual(providers['pokebot'].base, poke.OFFICIAL_BASE)

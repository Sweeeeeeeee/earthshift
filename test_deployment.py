"""Regression checks for a standalone site mounted under a URL prefix."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import server


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        server.asset_content.cache_clear()
        self.addCleanup(server.asset_content.cache_clear)

    def test_prefixed_page_and_login_link(self):
        with patch.multiple(server, BASE_PATH='/games/earthshift', PORTAL_ACCOUNT=False,
                            LOGIN_URL='/login?next=chess&site=games'):
            page, _ = server.asset_content(server.SITE / 'index.html', False)
        self.assertIn(b'data-earthshift-base="/games/earthshift"', page)
        self.assertIn(b'href="/games/earthshift/earthshift.css"', page)
        self.assertIn(b'src="/games/earthshift/earthshift.js"', page)
        self.assertIn(b'href="/login?next=chess&amp;site=games"', page)
        self.assertNotIn(b'/_auth/account.js', page)

    def test_portal_widget_is_opt_in(self):
        with patch.multiple(server, BASE_PATH='', PORTAL_ACCOUNT=True, LOGIN_URL='/login'):
            page, _ = server.asset_content(server.SITE / 'index.html', False)
        self.assertIn(b'data-earthshift-base=""', page)
        self.assertIn(b'src="/_auth/account.js"', page)
        self.assertNotIn(b'href="/login"', page)

    def test_root_health_and_prefixed_room_routes(self):
        handler = object.__new__(server.Handler)
        handler.command = 'GET'
        handler.headers = {}
        handler.server = SimpleNamespace(store=None)
        handler.send_json = lambda status, data: (status, data)
        handler.static_asset = lambda path: path.name
        with patch.object(server, 'BASE_PATH', '/games/earthshift'):
            handler.path = '/health'
            self.assertEqual(handler.service(), (200, {'ok': True}))
            handler.path = '/games/earthshift/health'
            self.assertEqual(handler.service(), (200, {'ok': True}))
            handler.path = '/games/earthshift/room/abcdefghijklmnop'
            self.assertEqual(handler.service(), 'index.html')
            handler.path = '/earthshift.js'
            with self.assertRaises(server.RequestError) as error:
                handler.service()
            self.assertEqual(error.exception.status, 404)

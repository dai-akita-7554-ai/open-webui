"""Run in an isolated Open WebUI test environment."""

import ipaddress
import unittest
from unittest.mock import patch

from open_webui.utils.vault_extract import extract
from open_webui.utils.vault_fetch import target, validate_addresses
from open_webui.utils.vault_web import clean_results


class WebTests(unittest.TestCase):
    @patch('open_webui.utils.vault_fetch.WEB_FETCH_FILTER_LIST', [])
    def test_private_and_directly_connected_addresses(self):
        local = [ipaddress.ip_network('8.8.8.0/24')]
        for address in ('127.0.0.1', '10.0.0.1', '::1', '::ffff:127.0.0.1', '8.8.8.8'):
            with self.assertRaises(ValueError):
                validate_addresses('example.org', ['1.1.1.1', address], local)

    def test_redirect_and_result_filter(self):
        with self.assertRaises(ValueError):
            target('https://:pass@example.invalid/', target('https://example.invalid/'))
        for value in ('file:///example', 'https://name@example.org', 'ftp://example.org', 'https://example.org:9999'):
            with self.assertRaises(ValueError):
                target(value)
        self.assertEqual(clean_results([{'href': 'javascript:void(0)'}], 1), [])

    def test_extract(self):
        html = b'<title>Test</title><main><nav>navigation</nav><article>paper<script>ignore</script></article></main>'
        self.assertEqual(extract(html, 'text/html')['text'], 'paper')

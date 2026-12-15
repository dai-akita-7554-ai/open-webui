"""No model or outbound connection is needed for these checks."""

import unittest

from open_webui.models.vault_limits import VaultLimits
from open_webui.utils.vault_embedding import endpoint
from pydantic import ValidationError


class EmbeddingTests(unittest.TestCase):
    def test_local_embedding_paths(self):
        self.assertEqual(endpoint('http://localhost/v1/', 'openai').path, '/v1/embeddings')
        self.assertEqual(endpoint('http://[::1]', 'ollama').path, '/api/embed')

    def test_reject_remote_or_ambiguous_embedding_service(self):
        for url in ('https://example.org/v1', 'http://user@localhost', 'http://localhost?next=remote', 'file:///model'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                endpoint(url, 'openai')

    def test_default_limits_and_overrides(self):
        self.assertEqual(VaultLimits().topK, 6)
        self.assertEqual(VaultLimits(topK=8).topK, 8)
        for data in ({'topK': 0}, {'indexSeconds': 7201}, {'batchMB': '500'}, {'unsafe': 1}):
            with self.subTest(data=data), self.assertRaises(ValidationError):
                VaultLimits.model_validate(data)

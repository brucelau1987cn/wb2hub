"""Keep the two standalone Compose entry points identical; no runtime imports."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ComposeFilesTest(unittest.TestCase):
    def test_explicit_docker_compose_entry_matches_existing_default(self):
        entry = ROOT / 'docker-compose.yml'
        self.assertTrue(entry.is_file(), 'docker-compose.yml must be available as a standalone entry')
        self.assertEqual(entry.read_bytes(), (ROOT / 'compose.yml').read_bytes(),
                         'Update both Compose entry points together')

    def test_defaults_pull_ghcr_without_building(self):
        text = (ROOT / 'compose.yml').read_text()
        self.assertIn('image: ghcr.io/brucelau1987cn/wb2hub:${WB2HUB_TAG:-latest}', text)
        self.assertNotIn('build:', text)
        self.assertNotIn('pull_policy:', text)
        self.assertIn('container_name: wb2hub', text)
        self.assertIn('127.0.0.1:${PORT:-7863}:7863', text)
        self.assertIn('${API_KEY:?Set API_KEY in .env}', text)
        for mount in ('accounts', 'usage', 'subbridge-data'):
            self.assertIn(f'./{mount}:/app/{mount}', text)
        self.assertEqual(text.count(':/app/'), 3)

    def test_local_build_is_an_explicit_standalone_entry(self):
        path = ROOT / 'compose.build.yml'
        self.assertTrue(path.is_file(), 'Local builds need a standalone entry')
        text = path.read_text()
        self.assertIn('build: .', text)
        self.assertIn('image: wb2hub:local', text)
        self.assertIn('API_KEY: ${API_KEY:?Set API_KEY in .env}', text)
        self.assertNotIn('extends:', text)


if __name__ == '__main__':
    unittest.main()

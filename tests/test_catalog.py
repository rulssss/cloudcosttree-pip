"""The launcher keeps the newer of ~/.cloudcosttree/prices.json and the
release's prices.json. Run: python -m unittest discover -s tests"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cloudcosttree import launcher  # noqa: E402


def catalog(last_updated=None, updated=None, body='"regions": {}'):
    meta = ['"region": "us-east-1"']
    if updated:
        meta.append(f'"updated": "{updated}"')
    if last_updated:
        meta.append(f'"last_updated": "{last_updated}"')
    return '{\n  "metadata": {' + ", ".join(meta) + "},\n  " + body + "\n}\n"


class InstallReleaseCatalog(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.local = self.dir / "prices.json"
        self.release = self.dir / "release-asset.json"

    def install(self, release_text):
        self.release.write_text(release_text)

        def fake_download(url, dest):
            self.assertTrue(url.endswith("/prices.json"), url)
            shutil.copyfile(self.release, dest)

        with mock.patch.object(launcher, "_download", side_effect=fake_download):
            launcher._install_release_catalog(self.local)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(["prices.json", "release-asset.json"]),
                         "no temporary file left behind")
        return self.local.read_text()

    def test_no_local_catalog_takes_the_release(self):
        rel = catalog("2026-12-22T16:24:04Z")
        self.assertEqual(self.install(rel), rel)

    def test_newer_local_catalog_is_kept(self):
        # The CLI refreshed it after the release was built.
        local = catalog("2026-12-30T04:00:00Z", body='"regions": {"refreshed": {}}')
        self.local.write_text(local)
        self.assertEqual(self.install(catalog("2026-12-22T16:24:04Z")), local)

    def test_older_local_catalog_is_replaced(self):
        # The truncated 2026-12-20 catalog, replaced by a newer release's.
        self.local.write_text(catalog("2026-12-20T05:00:00Z"))
        rel = catalog("2026-12-22T16:24:04Z")
        self.assertEqual(self.install(rel), rel)

    def test_same_catalog_is_kept(self):
        local = catalog("2026-12-22T16:24:04Z")
        self.local.write_text(local)
        self.assertEqual(self.install(catalog("2026-12-22T16:24:04Z", body='"regions": {"x": {}}')), local)

    def test_date_only_marker_compares_too(self):
        # Older catalogs carry only metadata.updated.
        self.local.write_text(catalog(updated="2026-11-01"))
        rel = catalog("2026-12-22T16:24:04Z")
        self.assertEqual(self.install(rel), rel)

    def test_unreadable_local_catalog_is_replaced(self):
        self.local.write_text("not json")
        rel = catalog("2026-12-22T16:24:04Z")
        self.assertEqual(self.install(rel), rel)

    def test_release_without_marker_keeps_a_dated_local_catalog(self):
        local = catalog("2026-12-22T16:24:04Z")
        self.local.write_text(local)
        self.assertEqual(self.install("<html>not a catalog</html>"), local)

    def test_failed_download_keeps_the_local_catalog(self):
        local = catalog("2026-12-22T16:24:04Z")
        self.local.write_text(local)
        with mock.patch.object(launcher, "_download", side_effect=RuntimeError("offline")):
            launcher._install_release_catalog(self.local)
        self.assertEqual(self.local.read_text(), local)

    def test_reads_only_the_start_of_a_real_catalog(self):
        # CCT_REAL_CATALOG=/path/to/Cost_tree/data/prices.json
        real = os.environ.get("CCT_REAL_CATALOG")
        if not real:
            self.skipTest("set CCT_REAL_CATALOG to a real prices.json")
        t = launcher._catalog_updated_at(Path(real))
        self.assertIsNotNone(t)
        self.assertIsNotNone(t.tzinfo)


if __name__ == "__main__":
    unittest.main()

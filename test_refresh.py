"""Tests for artifact/refresh.sh, run on a copy with a stub burndown.py."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "artifact" / "refresh.sh"

# Prints page.txt for --json and phone.txt for --iphone; fails without them.
STUB = '''import pathlib, sys
name = {"--json": "page.txt", "--iphone": "phone.txt"}[sys.argv[1]]
print((pathlib.Path(__file__).parent / name).read_text())
'''


class Refresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.art = self.root / "artifact"
        self.art.mkdir()
        shutil.copy(SCRIPT, self.art)
        (self.root / "burndown.py").write_text(STUB)
        self.page_new = self.art / "data.json.new"
        self.widget_new = self.art / "widget-new" / "data.json"
        self.figures("one")

    def figures(self, page, phone=None):
        (self.root / "page.txt").write_text(page)
        (self.root / "phone.txt").write_text(phone or f"phone {page}")

    def refresh(self):
        return subprocess.run([self.art / "refresh.sh"], capture_output=True, text=True)

    def says(self, word):
        done = self.refresh()
        self.assertEqual((done.stdout, done.returncode), (word + "\n", 0), done.stderr)

    def publish_page(self):
        self.page_new.rename(self.art / "data.json")

    def publish_widget(self):
        self.widget_new.rename(self.art / "widget-data.json")

    def test_both_published_is_unchanged(self):
        self.says("CHANGED")
        self.assertEqual(self.widget_new.read_text().strip(), "phone one")
        self.publish_page()
        self.publish_widget()
        self.says("UNCHANGED")
        self.assertFalse(self.page_new.exists())
        self.assertFalse(self.widget_new.exists())

    def test_failed_widget_is_retried_until_published(self):
        self.says("CHANGED")
        self.publish_page()
        self.says("WIDGET")
        self.assertFalse(self.page_new.exists())
        self.says("WIDGET")
        self.publish_widget()
        self.says("UNCHANGED")

    def test_failed_page_is_retried_when_the_widget_went_out(self):
        self.says("CHANGED")
        self.publish_widget()
        self.says("CHANGED")
        self.assertTrue(self.page_new.exists())

    def test_retry_sends_current_figures(self):
        self.says("CHANGED")
        self.publish_page()
        self.figures("one", "phone later")
        self.says("WIDGET")
        self.assertEqual(self.widget_new.read_text().strip(), "phone later")

    def test_no_estimate_leaves_no_widget_file(self):
        self.figures("one", "null")
        self.says("CHANGED")
        self.assertFalse(self.widget_new.exists())
        self.publish_page()
        self.says("UNCHANGED")

    def test_estimate_lost_while_waiting_drops_the_retry(self):
        self.says("CHANGED")
        self.publish_page()
        self.figures("one", "null")
        self.says("UNCHANGED")
        self.assertFalse(self.widget_new.exists())

    def test_a_failure_says_nothing_and_keeps_the_waiting_widget(self):
        self.says("CHANGED")
        self.publish_page()
        (self.root / "phone.txt").unlink()
        done = self.refresh()
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")
        self.assertEqual(self.widget_new.read_text().strip(), "phone one")


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the shared release notes template, idempotent publisher, and split workflows."""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

from scripts.publish_github_release import (
    DEFAULT_TEMPLATE_PATH,
    publish_release_assets,
    render_release_notes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _cp(args: list[str], rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=args, returncode=rc, stdout=stdout, stderr=stderr)


class TestPublishGitHubRelease(unittest.TestCase):
    """Verify bilingual release note rendering and race-free gh release publish logic."""

    def test_render_real_template_substitutes_version_and_is_bilingual(self) -> None:
        text = render_release_notes(REPO_ROOT / DEFAULT_TEMPLATE_PATH, "0.6.1")
        self.assertIn("## Scan Studio for Epson v0.6.1", text)
        self.assertIn("## 한국어 안내 (Korean)", text)
        self.assertIn("ScanStudioForEpson_v0.6.1_win64_portable.zip", text)
        self.assertIn("ScanStudioForEpson_v0.6.1_macos_arm64.zip", text)
        self.assertIn("ScanStudioForEpson_v0.6.1_macos_x86_64.zip", text)
        self.assertIn("release-windows.yml", text)
        self.assertIn("release-macos-arm64.yml", text)
        self.assertIn("release-macos-intel.yml", text)
        self.assertIn("README_EN.md", text)
        self.assertNotIn("__VER__", text)

    def test_creates_release_when_missing(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, **_kw):
            calls.append(list(args))
            if args[:3] == ["gh", "release", "view"]:
                return _cp(args, rc=1, stderr="release not found")
            if args[:3] == ["gh", "release", "create"]:
                return _cp(args, rc=0)
            raise AssertionError(f"Unexpected call: {args}")

        with tempfile.TemporaryDirectory() as tmpdir:
            asset = Path(tmpdir) / "app.zip"
            asset.write_bytes(b"zip-bytes")
            publish_release_assets(
                "v0.6.1",
                "0.6.1",
                [asset],
                template_path=REPO_ROOT / DEFAULT_TEMPLATE_PATH,
                retry_delay_s=0.0,
                runner=fake_run,
            )

        self.assertEqual([c[:3] for c in calls], [["gh", "release", "view"], ["gh", "release", "create"]])
        self.assertIn(str(asset), calls[1])
        self.assertIn("--title", calls[1])
        self.assertIn("Scan Studio for Epson v0.6.1", calls[1])

    def test_uploads_to_existing_release_without_and_with_update_notes(self) -> None:
        for update_notes in (False, True):
            calls: list[list[str]] = []

            def fake_run(args, **_kw):
                calls.append(list(args))
                return _cp(args, rc=0)

            with tempfile.TemporaryDirectory() as tmpdir:
                asset = Path(tmpdir) / "app.exe"
                asset.write_bytes(b"exe-bytes")
                publish_release_assets(
                    "v0.6.1",
                    "0.6.1",
                    [asset],
                    template_path=REPO_ROOT / DEFAULT_TEMPLATE_PATH,
                    update_notes=update_notes,
                    retry_delay_s=0.0,
                    runner=fake_run,
                )

            expected = [["gh", "release", "view"], ["gh", "release", "upload"]]
            if update_notes:
                expected.append(["gh", "release", "edit"])
            self.assertEqual([c[:3] for c in calls], expected)
            self.assertIn("--clobber", calls[1])

    def test_retries_and_uploads_after_concurrent_create_race(self) -> None:
        calls: list[list[str]] = []
        state = {"view_count": 0}

        def fake_run(args, **_kw):
            calls.append(list(args))
            if args[:3] == ["gh", "release", "view"]:
                state["view_count"] += 1
                return _cp(args, rc=1 if state["view_count"] == 1 else 0)
            if args[:3] == ["gh", "release", "create"]:
                return _cp(args, rc=1, stderr="HTTP 422: already_exists")
            if args[:3] == ["gh", "release", "upload"]:
                return _cp(args, rc=0)
            raise AssertionError(f"Unexpected call: {args}")

        with tempfile.TemporaryDirectory() as tmpdir:
            asset = Path(tmpdir) / "mac.zip"
            asset.write_bytes(b"mac-bytes")
            publish_release_assets(
                "v0.6.1",
                "0.6.1",
                [asset],
                template_path=REPO_ROOT / DEFAULT_TEMPLATE_PATH,
                retry_delay_s=0.0,
                runner=fake_run,
            )

        self.assertEqual(
            [c[:3] for c in calls],
            [
                ["gh", "release", "view"],
                ["gh", "release", "create"],
                ["gh", "release", "view"],
                ["gh", "release", "upload"],
            ],
        )

    def test_missing_or_empty_asset_fails_fast_without_calling_gh(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, **_kw):
            calls.append(list(args))
            return _cp(args, rc=0)

        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "nope.zip"
            with self.assertRaises(FileNotFoundError):
                publish_release_assets(
                    "v0.6.1",
                    "0.6.1",
                    [missing],
                    template_path=REPO_ROOT / DEFAULT_TEMPLATE_PATH,
                    runner=fake_run,
                )

            empty = Path(tmpdir) / "empty.zip"
            empty.write_bytes(b"")
            with self.assertRaises(ValueError):
                publish_release_assets(
                    "v0.6.1",
                    "0.6.1",
                    [empty],
                    template_path=REPO_ROOT / DEFAULT_TEMPLATE_PATH,
                    runner=fake_run,
                )

        self.assertEqual(calls, [])

    def test_split_workflow_files_valid_and_monolithic_removed(self) -> None:
        self.assertFalse((WORKFLOWS_DIR / "release.yml").exists())
        expected_runners = {
            "release-windows.yml": "windows-latest",
            "release-macos-arm64.yml": "macos-latest",
            "release-macos-intel.yml": "macos-15-intel",
        }
        for fname, runner_label in expected_runners.items():
            wf_path = WORKFLOWS_DIR / fname
            self.assertTrue(wf_path.is_file(), f"Missing workflow: {wf_path}")
            text = wf_path.read_text(encoding="utf-8")
            if yaml is not None:
                data = yaml.safe_load(text)
                self.assertIsInstance(data, dict)
                self.assertIn("jobs", data)
                self.assertEqual(len(data["jobs"]), 1, f"{fname} should have a single independent job")
                job = next(iter(data["jobs"].values()))
                self.assertEqual(job.get("runs-on"), runner_label)
            else:
                self.assertIn(f"runs-on: {runner_label}", text)
            self.assertIn("scripts/publish_github_release.py", text)
            self.assertIn(".github/release_notes_template.md", text)
            self.assertIn("README_EN.md", text)
            self.assertIn("epson_studio.i18n", text)
            self.assertIn("epson_studio.locales.ko", text)
            self.assertIn("epson_studio.locales.en", text)
            self.assertNotIn("Waiting for release", text)


if __name__ == "__main__":
    unittest.main()

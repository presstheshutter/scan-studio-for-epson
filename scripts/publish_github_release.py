# SPDX-License-Identifier: GPL-3.0-or-later
"""Race-free idempotent GitHub Release publisher for independent platform CI workflows."""
from __future__ import annotations

import argparse
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
from typing import Callable, Optional, Sequence

DEFAULT_TEMPLATE_PATH = Path(".github/release_notes_template.md")


def render_release_notes(template_path: Path, version: str) -> str:
    """Load the bilingual release notes template and substitute __VER__ with version."""
    ver = str(version or "").strip()
    if not ver:
        raise ValueError("version must not be empty")
    raw = Path(template_path).read_text(encoding="utf-8")
    rendered = raw.replace("__VER__", ver).strip() + "\n"
    if "__VER__" in rendered or not rendered.strip():
        raise ValueError(f"Failed to render release notes template: {template_path}")
    return rendered


def _run_cmd(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    args: list[str],
) -> subprocess.CompletedProcess[str]:
    return runner(args, capture_output=True, text=True, check=False)


def publish_release_assets(
    tag: str,
    version: str,
    assets: Sequence[Path],
    *,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    title: Optional[str] = None,
    update_notes: bool = False,
    max_attempts: int = 5,
    retry_delay_s: float = 2.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> None:
    """Create the release if missing, or upload assets with --clobber if it already exists.

    Handles concurrent creation races across independent Windows/macOS arm64/macOS Intel
    workflows by retrying: if `gh release create` loses a race, the next attempt sees the
    existing release via `gh release view` and attaches assets with `gh release upload --clobber`.
    """
    tag_s = str(tag or "").strip()
    if not tag_s:
        raise ValueError("tag must not be empty")
    if not assets:
        raise ValueError("at least one asset path is required")

    asset_paths: list[Path] = []
    for raw_asset in assets:
        p = Path(raw_asset)
        if not p.is_file():
            raise FileNotFoundError(f"Missing release asset: {p}")
        if p.stat().st_size <= 0:
            raise ValueError(f"Empty release asset: {p}")
        asset_paths.append(p)
    asset_strs = [str(p) for p in asset_paths]

    rel_title = str(title).strip() if title else f"Scan Studio for Epson {tag_s}"
    notes_text = render_release_notes(template_path, version)
    attempts = max(1, int(max_attempts))

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".md",
        prefix="release_notes_",
        delete=False,
    ) as tmp:
        tmp.write(notes_text)
        notes_file = Path(tmp.name)

    last_err = ""
    try:
        for attempt in range(1, attempts + 1):
            view_res = _run_cmd(runner, ["gh", "release", "view", tag_s])
            if view_res.returncode == 0:
                up_res = _run_cmd(
                    runner,
                    ["gh", "release", "upload", tag_s, *asset_strs, "--clobber"],
                )
                if up_res.returncode == 0:
                    if update_notes:
                        edit_res = _run_cmd(
                            runner,
                            [
                                "gh",
                                "release",
                                "edit",
                                tag_s,
                                "--title",
                                rel_title,
                                "--notes-file",
                                str(notes_file),
                            ],
                        )
                        if edit_res.returncode != 0:
                            last_err = (edit_res.stderr or edit_res.stdout or "gh release edit failed").strip()
                            print(
                                f"[publish] Attempt {attempt}/{attempts}: edit failed: {last_err}",
                                file=sys.stderr,
                            )
                            if attempt < attempts and retry_delay_s > 0.0:
                                time.sleep(retry_delay_s + random.uniform(0.0, 0.5))
                                continue
                            break
                    print(f"[publish] Uploaded {len(asset_strs)} asset(s) to existing release {tag_s}.")
                    return
                last_err = (up_res.stderr or up_res.stdout or "gh release upload failed").strip()
                print(f"[publish] Attempt {attempt}/{attempts}: upload failed: {last_err}", file=sys.stderr)
            else:
                create_res = _run_cmd(
                    runner,
                    [
                        "gh",
                        "release",
                        "create",
                        tag_s,
                        *asset_strs,
                        "--title",
                        rel_title,
                        "--notes-file",
                        str(notes_file),
                    ],
                )
                if create_res.returncode == 0:
                    print(f"[publish] Created release {tag_s} with {len(asset_strs)} asset(s).")
                    return
                last_err = (create_res.stderr or create_res.stdout or "gh release create failed").strip()
                print(
                    f"[publish] Attempt {attempt}/{attempts}: create failed (may have raced): {last_err}",
                    file=sys.stderr,
                )

            if attempt < attempts and retry_delay_s > 0.0:
                time.sleep(retry_delay_s + random.uniform(0.0, 0.5))
    finally:
        try:
            notes_file.unlink(missing_ok=True)
        except OSError:
            pass

    raise RuntimeError(f"Failed to publish assets to release '{tag_s}' after {attempts} attempts: {last_err}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently create or upload assets to a GitHub Release."
    )
    parser.add_argument("--tag", required=True, help="Release tag (e.g. v0.6.0)")
    parser.add_argument("--version", required=True, help="App semantic version without 'v' (e.g. 0.6.0)")
    parser.add_argument(
        "--template",
        type=Path,
        default=DEFAULT_TEMPLATE_PATH,
        help="Path to release notes markdown template",
    )
    parser.add_argument("--title", default=None, help="Optional release title override")
    parser.add_argument(
        "--update-notes",
        action="store_true",
        help="Update release title & notes even when the release already exists",
    )
    parser.add_argument("--max-attempts", type=int, default=5, help="Retry count for races/transient errors")
    parser.add_argument("--retry-delay", type=float, default=2.0, help="Base retry delay in seconds")
    parser.add_argument("assets", nargs="+", type=Path, help="Asset file paths to upload")
    args = parser.parse_args(argv)

    publish_release_assets(
        tag=args.tag,
        version=args.version,
        assets=args.assets,
        template_path=args.template,
        title=args.title,
        update_notes=bool(args.update_notes),
        max_attempts=args.max_attempts,
        retry_delay_s=args.retry_delay,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

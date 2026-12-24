import gzip
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.publish_results import (
    build_release_metadata,
    prepare_pages_site,
    prepare_release_assets,
)


class PublishResultsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.workspace = Path(self.temp_dir.name)
        self.output = self.workspace / "output"
        self.output.mkdir()
        self.previous_cwd = Path.cwd()
        os.chdir(self.workspace)
        self.addCleanup(os.chdir, self.previous_cwd)

    def _write(self, relative_path, content=b"data"):
        path = self.output / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_builds_readable_release_metadata_in_configured_time_zone(self):
        metadata = build_release_metadata(
            "Asia/Shanghai",
            now=datetime(2026, 9, 20, 2, 30, tzinfo=timezone.utc),
        )

        self.assertEqual(
            metadata,
            {
                "tag": "playlist-20260920-103000-utc-plus-0800",
                "title": "Generated playlist · 2026-09-20 10:30:00 (Asia/Shanghai)",
                "generated_at": "2026-09-20T10:30:00+08:00",
            },
        )

    def test_prepares_canonical_results_and_known_logs(self):
        self._write("custom/user_result.txt", b"Demo,http://example.com\n")
        self._write("custom/user_result.m3u", b"#EXTM3U\n")
        self._write("ipv4/result.txt", b"IPv4,http://example.com\n")
        self._write("epg/epg.gz", b"gzip-data")
        log_names = (
            "log.log", "runtime.jsonl", "result.log", "result.jsonl",
            "speed_test.log", "speed_test.jsonl", "statistic.log",
            "statistic.jsonl", "unmatch.log", "unmatch.jsonl",
        )
        for name in log_names:
            self._write(f"log/{name}", b"" if name == "unmatch.log" else b"log data")
        self._write("log/private.log", b"excluded log")
        self._write("data/channel_results.db", b"private database")

        destination = self.workspace / "release-assets"
        prepare_release_assets(
            final_file="output/custom/user_result.txt",
            destination=destination,
        )

        self.assertEqual(
            {path.name for path in destination.iterdir()},
            {
                "result.txt",
                "result.m3u",
                "ipv4.txt",
                "epg.gz",
                *log_names,
            },
        )
        self.assertEqual((destination / "unmatch.log").stat().st_size, 0)
        self.assertNotIn("private.log", {path.name for path in destination.iterdir()})
        self.assertNotIn("channel_results.db", {path.name for path in destination.iterdir()})

    def test_rejects_final_file_outside_output_directory(self):
        secret = self.workspace / "secret.txt"
        secret.write_text("secret", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "must be inside"):
            prepare_release_assets(
                final_file=secret,
                destination=self.workspace / "release-assets",
            )

    def test_rejects_empty_or_oversized_final_file(self):
        final_file = self._write("result.txt", b"")
        with self.assertRaisesRegex(ValueError, "is empty"):
            prepare_release_assets(
                final_file=final_file,
                destination=self.workspace / "empty-assets",
            )

        final_file.write_bytes(b"too large")
        with patch("scripts.publish_results.MAX_RELEASE_ASSET_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "exceeds"):
                prepare_release_assets(
                    final_file=final_file,
                    destination=self.workspace / "large-assets",
                )

    def test_prepares_pages_site_with_pages_links(self):
        assets = self.workspace / "release-assets"
        assets.mkdir()
        asset_contents = {
            "result.txt": b"Demo,http://example.com\n",
            "result.m3u": b"#EXTM3U\n",
            "ipv4.txt": b"IPv4,http://example.com\n",
            "ipv4.m3u": b"#EXTM3U\n",
            "ipv6.txt": b"IPv6,http://example.com\n",
            "ipv6.m3u": b"#EXTM3U\n",
            "epg.gz": gzip.compress(b"<tv></tv>"),
            "epg.xml": b"<tv></tv>",
            "result.log": b"result log",
            "unmatch.log": b"",
            "log.log": b"runtime log",
            "runtime.jsonl": b"{}\n",
            "result.jsonl": b"{}\n",
            "speed_test.log": b"speed log",
            "speed_test.jsonl": b"{}\n",
            "statistic.log": b"statistics log",
            "statistic.jsonl": b"{}\n",
            "unmatch.jsonl": b"{}\n",
        }
        for name, content in asset_contents.items():
            (assets / name).write_bytes(content)

        site = self.workspace / "pages-site"
        result = prepare_pages_site(
            assets_directory=assets,
            destination=site,
            pages_base_url="https://owner.github.io/repository/",
            repository="owner/repository",
            generated_at="2026-09-20T12:00:00+00:00",
            release_tag="playlist-20260920-200000-utc-plus-0800",
        )

        page_names = set(asset_contents) - {
            "log.log", "runtime.jsonl", "result.jsonl", "speed_test.log",
            "speed_test.jsonl", "statistic.log", "statistic.jsonl", "unmatch.jsonl",
        }
        self.assertEqual(
            {path.name for path in site.iterdir()},
            {
                *page_names,
                "favicon.svg",
                "index.html",
                "viewer.html",
            },
        )
        self.assertEqual(result["pages_base_url"], "https://owner.github.io/repository")
        index = (site / "index.html").read_text(encoding="utf-8")
        for name in page_names:
            self.assertIn(f"https://owner.github.io/repository/{name}", index)
            self.assertIn(f'data-copy-url="https://owner.github.io/repository/{name}"', index)
        self.assertIn('<span lang="zh-CN">完整结果</span><span lang="en">All networks</span>', index)
        self.assertIn("复制在线订阅地址，或预览并下载本次生成的文件", index)
        self.assertIn("完整播放列表", index)
        self.assertIn("完整文本列表", index)
        self.assertIn('<span lang="zh-CN">IPv4 结果</span><span lang="en">IPv4 only</span>', index)
        self.assertIn('<span lang="zh-CN">IPv6 结果</span><span lang="en">IPv6 only</span>', index)
        self.assertIn('<span lang="zh-CN">节目单</span><span lang="en">Programme guide</span>', index)
        self.assertIn('<span lang="zh-CN">结果记录</span><span lang="en">Result records</span>', index)
        for name in page_names:
            self.assertIn(
                f'href="https://owner.github.io/repository/viewer.html?file={name}"',
                index,
            )
            self.assertIn(
                f'href="https://github.com/owner/repository/releases/download/playlist-20260920-200000-utc-plus-0800/{name}" target="_blank" rel="noopener noreferrer"',
                index,
            )
        for name in set(asset_contents) - page_names:
            self.assertNotIn(f"https://owner.github.io/repository/{name}", index)
        self.assertNotIn("发布信息 / Publication details", index)
        self.assertNotIn("manifest.json", index)
        self.assertNotIn("SHA256SUMS.txt", index)
        self.assertNotIn('class="usage"', index)
        self.assertNotIn("Player subscription", index)
        self.assertNotIn("Download &amp; Save", index)
        self.assertIn(
            "https://github.com/owner/repository/releases/tag/playlist-20260920-200000-utc-plus-0800",
            index,
        )
        self.assertNotIn("https://github.com/Guovin/iptv-api/releases", index)
        self.assertIn('class="inline-release-link"', index)
        self.assertIn('rel="noopener noreferrer">Release</a>', index)
        self.assertNotIn(">owner/repository Release</a>", index)
        self.assertIn("2026-09-20T12:00:00+00:00", index)
        self.assertIn('<link rel="icon" href="favicon.svg" type="image/svg+xml">', index)
        self.assertIn('class="brand-mark" src="favicon.svg"', index)
        self.assertEqual(index.count('class="card-action copy-action"'), 10)
        self.assertEqual(index.count('class="card-action preview-action"'), 10)
        self.assertEqual(index.count('class="card-action download-action"'), 10)
        self.assertIn(
            'href="https://owner.github.io/repository/viewer.html?file=result.m3u"',
            index,
        )
        self.assertIn(
            'href="https://github.com/owner/repository/releases/download/playlist-20260920-200000-utc-plus-0800/epg.gz"',
            index,
        )
        viewer = (site / "viewer.html").read_text(encoding="utf-8")
        self.assertIn('new TextDecoder("utf-8").decode(buffer)', viewer)
        self.assertIn("文件不存在或不支持浏览器预览。", viewer)
        self.assertIn('"result.m3u"', viewer)
        self.assertIn('"epg.gz"', viewer)
        self.assertIn('new DecompressionStream("gzip")', viewer)
        self.assertIn('"unmatch.log"', viewer)
        self.assertNotIn('"unmatch.jsonl"', viewer)
        self.assertIn('navigator.clipboard.writeText(value)', index)
        self.assertIn('label.textContent = document.documentElement.lang === "en" ? "Copied" : "已复制"', index)
        self.assertIn('role="status" aria-live="polite"', index)
        self.assertIn('html[lang="zh-CN"] [lang="en"]', index)
        self.assertIn('data-language="en"', index)
        self.assertIn('localStorage.getItem("iptv-pages-language")', index)
        self.assertIn('data-language="en"', viewer)
        self.assertIn(
            "grid-template-columns: repeat(2, minmax(0, 1fr))",
            index,
        )
        self.assertIn('.download-action { grid-column: 1 / -1;', index)
        self.assertNotIn("结果已发布 / Results published", index)
        self.assertNotIn("secondary-action", index)
        self.assertNotIn("border: 1px solid rgba(255, 255, 255, 0.42)", index)
        self.assertNotIn("Upstream results notice", index)
        self.assertNotIn("fonts.googleapis.com", index)
        self.assertNotIn("CDN accelerated links", index)

    def test_pages_site_marks_upstream_results_with_fork_guidance(self):
        assets = self.workspace / "release-assets"
        assets.mkdir()
        (assets / "result.txt").write_text("Demo,http://example.com\n", encoding="utf-8")
        site = self.workspace / "pages-site"
        prepare_pages_site(
            assets_directory=assets,
            destination=site,
            pages_base_url="https://guovin.github.io/iptv-api",
            repository="Guovin/iptv-api",
            release_tag="playlist-20260920-200100-utc-plus-0800",
        )

        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn('<span lang="zh-CN">主仓库结果说明</span><span lang="en">Upstream results notice</span>', index)
        self.assertIn("主仓库发布的 Pages 链接和 Release 结果仅用于功能测试", index)
        self.assertIn(
            "https://github.com/Guovin/iptv-api/releases/tag/playlist-20260920-200100-utc-plus-0800",
            index,
        )
        self.assertEqual(
            index.count('href="https://github.com/Guovin/iptv-api/fork"'),
            2,
        )
        self.assertIn(">Fork 项目</a>", index)
        self.assertIn(">Fork the project</a>", index)

    def test_pages_site_omits_unavailable_optional_results(self):
        assets = self.workspace / "release-assets"
        assets.mkdir()
        (assets / "result.txt").write_text("Demo,http://example.com\n", encoding="utf-8")

        site = self.workspace / "pages-site"
        prepare_pages_site(
            assets_directory=assets,
            destination=site,
            pages_base_url="https://owner.github.io/repository",
        )

        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn("https://owner.github.io/repository/result.txt", index)
        self.assertIn('href="./result.txt" download="result.txt"', index)
        self.assertNotIn("IPv4 only", index)
        self.assertNotIn("IPv6 only", index)
        self.assertNotIn("Programme guide", index)
        self.assertNotIn("Run logs", index)
        self.assertNotIn("发布信息 / Publication details", index)

    def test_rejects_invalid_pages_url(self):
        with self.assertRaisesRegex(ValueError, "absolute HTTP"):
            prepare_pages_site(
                assets_directory=self.output,
                destination=self.workspace / "pages-site",
                pages_base_url="owner.github.io/repository",
            )

    def test_rejects_oversized_pages_site(self):
        assets = self.workspace / "release-assets"
        assets.mkdir()
        (assets / "result.txt").write_text("result", encoding="utf-8")

        with patch("scripts.publish_results.MAX_PAGES_SITE_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "site size limit"):
                prepare_pages_site(
                    assets_directory=assets,
                    destination=self.workspace / "pages-site",
                    pages_base_url="https://owner.github.io/repository",
                )


class PublishWorkflowTests(unittest.TestCase):
    def test_workflow_commits_generated_output(self):
        workflow = Path(".github/workflows/main.yml").read_text(encoding="utf-8")

        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("pipenv run dev", workflow)
        self.assertIn("git add .", workflow)
        self.assertIn('git commit -m "Github Action Auto Updated"', workflow)
        self.assertIn("git push --force", workflow)
        self.assertIn("scripts/convert_txiptv.py", workflow)

    def test_generated_output_stays_tracked(self):
        ignore_patterns = Path(".gitignore").read_text(encoding="utf-8").splitlines()

        self.assertIn("output/screenshots/", ignore_patterns)
        self.assertNotIn("/output/", ignore_patterns)

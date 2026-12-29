"""Offline release checks. The public catalog also checks GitHub metadata."""

from hashlib import sha256
import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from zlib import crc32

from scripts.build_release import ROOT, build
from tests.helpers import DOMAIN_PATH, backend_module


def read(path):
    return path.read_text(encoding="utf-8")


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(read(DOMAIN_PATH / "manifest.json"))
        self.version = self.manifest["version"]

    def test_integration_metadata_and_catalog_checks(self):
        const = backend_module("const")
        self.assertEqual(self.manifest["domain"], const.DOMAIN)
        self.assertEqual(DOMAIN_PATH.name, const.DOMAIN)
        self.assertEqual(self.version, const.VERSION)
        self.assertTrue(self.manifest["config_flow"])
        self.assertTrue(self.manifest["single_config_entry"])
        self.assertTrue(self.manifest["codeowners"])
        self.assertTrue(self.manifest["issue_tracker"].startswith("https://"))
        self.assertEqual(self.manifest["categories"], ["buttons_remotes", "climate.heat_pumps_air_conditioning"])
        self.assertEqual(self.manifest["connectivity"], ["infrared"])
        self.assertIn("infrared", self.manifest["dependencies"])
        hacs = json.loads(read(ROOT / "hacs.json"))
        self.assertEqual(hacs["name"], self.manifest["name"])
        self.assertFalse(hacs.get("zip_release"))
        self.assertTrue(hacs["render_readme"])
        workflow = read(ROOT / ".github/workflows/validate.yml")
        self.assertIn("uses: hacs/action@", workflow)
        self.assertIn("category: integration", workflow)
        self.assertNotRegex(workflow, r"(?m)^\s*ignore\s*:")
        self.assertIn("uses: home-assistant/actions/hassfest@", workflow)
        self.assertIn(f"## {self.version}", read(ROOT / "CHANGELOG.md"))

    def test_brand_files_have_valid_rgba_headers_and_chunks(self):
        for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
            with self.subTest(name=name):
                data = (DOMAIN_PATH / "brand" / name).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack_from(">I4sIIBB", data, 8), (13, b"IHDR", size, size, 8, 6))
                offset, chunks = 8, []
                while offset < len(data):
                    length, chunk = struct.unpack_from(">I4s", data, offset)
                    chunks.append(chunk)
                    end = offset + 8 + length
                    self.assertLessEqual(end + 4, len(data))
                    self.assertEqual(crc32(data[offset + 4:end]), struct.unpack_from(">I", data, end)[0])
                    offset = end + 4
                self.assertIn(b"IDAT", chunks)
                self.assertEqual(chunks[-1], b"IEND")

    def test_complete_versioned_frontend_graph(self):
        frontend = DOMAIN_PATH / "frontend"
        entry = frontend / "ir-pro-panel.js"
        self.assertIn(f"initial.version||'{self.version}'", read(entry))
        pending, seen = [entry], set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            for imported in re.findall(r"""(?m)^import .*?from ['"]\./([^'"]+)['"]""", read(path)):
                name, _, query = imported.partition("?")
                self.assertEqual(query, f"v={self.version}", imported)
                self.assertEqual(Path(name).name, name)
                pending.append(frontend / name)
        self.assertEqual(seen, set(frontend.glob("*.js")))

    def test_installation_in_both_languages_and_local_images(self):
        for path in (ROOT / "README.md", ROOT / "docs/README.es.md"):
            document = read(path)
            start, end = ("<!-- ha-marketplace:exclude-" + marker + " -->" for marker in ("start", "end"))
            self.assertEqual(document.count(start), 1)
            self.assertEqual(document.count(end), 1)
            before, install = document.split(start)
            install, after = install.split(end)
            self.assertIn("hacs_repository/?owner=K320X&repository=ir-pro&category=integration", install)
            self.assertIn("config_flow_start/?domain=ir_pro", after)
            self.assertIn("Broadlink", before)
            images = re.findall(r'<img src="([^"]+)"', document)
            self.assertTrue(images)
            for image in images:
                self.assertTrue((path.parent / image).is_file(), image)

    def test_zip_contains_the_installable_tree_only_and_is_reproducible(self):
        with TemporaryDirectory() as temp:
            output = Path(temp)
            receipt = build(output)
            archive = output / receipt["file"]
            self.assertEqual(receipt["version"], self.version)
            self.assertEqual(receipt["sha256"], sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(receipt, json.loads(read(output / "package.json")))
            self.assertEqual(receipt, build(output))
            files = {path.relative_to(DOMAIN_PATH.parent).as_posix(): path
                     for path in DOMAIN_PATH.rglob("*")
                     if path.is_file() and "__pycache__" not in path.parts
                     and path.suffix not in (".pyc", ".pyo")}
            with ZipFile(archive) as package:
                self.assertIsNone(package.testzip())
                self.assertEqual(package.namelist(), sorted(files))
                self.assertEqual(receipt["files"], len(files))
                for name, path in files.items():
                    self.assertEqual(package.read(name), path.read_bytes())
                self.assertEqual(package.read("ir_pro/LICENSE"), (ROOT / "LICENSE").read_bytes())

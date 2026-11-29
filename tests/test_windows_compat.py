from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from webserver import loader
from webserver.services import ssl_certificate
from webserver.utils import SimpleBookFormatter


class TestWindowsCompatibility(TestCase):
    def test_certificate_install_rejects_platform_without_file_locks(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "ssl"
            manager = ssl_certificate.SSLCertificateManager(target / "site.crt", target / "site.key")
            with mock.patch.object(ssl_certificate, "fcntl", None):
                with self.assertRaisesRegex(ssl_certificate.CertificateSaveError, "unavailable"):
                    manager.install(b"certificate", b"private key")
            self.assertFalse(target.exists())

    def test_atomic_write_works_without_fchmod(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "auto.py"
            os_without_fchmod = mock.Mock(wraps=loader.os)
            del os_without_fchmod.fchmod
            with mock.patch.object(loader, "os", os_without_fchmod):
                loader.atomic_write_text(path, "settings = {}\n")
                loader.atomic_write_text(path, "settings = {'installed': True}\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "settings = {'installed': True}\n")

    def test_cover_cache_uses_unix_timestamp_for_aware_datetime(self):
        east = timezone(timedelta(hours=8))
        book = {
            "id": 1,
            "title": "Sample",
            "rating": 0,
            "authors": ["Test"],
            "tags": [],
            "timestamp": datetime(1970, 1, 1, 7, 59, 59, 900000, tzinfo=east),
        }
        formatted = SimpleBookFormatter(book, "", "").format()
        self.assertEqual(formatted["img"], "/get/cover/1.jpg?t=-1")

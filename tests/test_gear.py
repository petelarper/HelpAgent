import os, sys, tempfile, unittest, urllib.error
from pathlib import Path
from unittest import mock

os.environ["HELPAGENT_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app, collect  # noqa: E402


def attr(tag, name, raw):
    n = name.encode()
    return bytes([tag]) + len(n).to_bytes(2, "big") + n + len(raw).to_bytes(2, "big") + raw


def int4(n):
    return n.to_bytes(4, "big", signed=True)


def printer_reply():
    """A hand-built IPP Get-Printer-Attributes reply: two inks, one reason to note."""
    return (b"\x01\x01\x00\x00\x00\x00\x00\x01" + b"\x04"
            + attr(0x23, "printer-state", int4(4))                    # processing
            + attr(0x42, "marker-names", b"Black") + attr(0x42, "", b"Cyan")
            + attr(0x21, "marker-levels", int4(80)) + attr(0x21, "", int4(15))
            + attr(0x44, "printer-state-reasons", b"none") + attr(0x44, "", b"media-low")
            + b"\x03")


class FakeReply:
    def __init__(self, data=b""):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=None):
        return self.data


class Tests(unittest.TestCase):
    def test_parse_ipp(self):
        self.assertEqual(collect.parse_ipp(printer_reply()), {
            "printer-state": [4],
            "marker-names": ["Black", "Cyan"],
            "marker-levels": [80, 15],
            "printer-state-reasons": ["none", "media-low"],
        })

    def test_parse_ipp_survives_junk(self):
        self.assertNotIn("printer-state", collect.parse_ipp(b"<html>not a printer</html>"))
        for cut in range(len(printer_reply())):   # a cut-off reply must never raise
            collect.parse_ipp(printer_reply()[:cut])

    def test_ipp_supplies_refuses_bad_host(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("must not connect")):
            self.assertIsNone(collect.ipp_supplies("-x"))

    def test_ipp_supplies_reads_printer(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeReply(printer_reply())) as opened:
            found = collect.ipp_supplies("printer.local")
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "http://printer.local:631/ipp/print")
        self.assertEqual(req.get_method(), "POST")
        self.assertTrue(req.data.startswith(b"\x01\x01\x00\x0b"))
        self.assertEqual(found, {
            "supplies": [{"name": "Black", "level": 80}, {"name": "Cyan", "level": 15}],
            "state": "printing",
            "reasons": ["media-low"],
        })

    def test_ipp_supplies_none_on_error_or_not_ipp(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            self.assertIsNone(collect.ipp_supplies("printer.local"))
        with mock.patch("urllib.request.urlopen", return_value=FakeReply(b"<html></html>")):
            self.assertIsNone(collect.ipp_supplies("printer.local"))

    def test_internet_check_tries_second_host(self):
        with mock.patch("urllib.request.urlopen", side_effect=[OSError("no"), FakeReply()]) as opened:
            self.assertTrue(collect.internet_ok())
        self.assertEqual(opened.call_count, 2)

    def test_internet_check_false_when_both_fail(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("no")):
            self.assertFalse(collect.internet_ok())

    def test_internet_check_counts_an_http_answer(self):
        err = urllib.error.HTTPError("https://www.google.com/generate_204", 403, "Forbidden", None, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            self.assertTrue(collect.internet_ok())

    def test_report_asks_printer_once_an_hour(self):
        app.GEAR_CACHE.clear()
        sent = []
        found = {"supplies": [{"name": "Black", "level": 80}], "state": "idle", "reasons": []}
        with mock.patch.object(collect, "ping", return_value=True), \
                mock.patch.object(collect, "ipp_supplies", return_value=found) as ipp, \
                mock.patch.object(collect, "internet_ok", return_value=True), \
                mock.patch.object(collect, "report", side_effect=lambda: {}), \
                mock.patch.object(app, "call", side_effect=lambda path, body=None: sent.append(body)):
            app.report([{"name": "Office printer", "host": "printer.local"}])
            app.report([{"name": "Office printer", "host": "printer.local"}])
        self.assertEqual(ipp.call_count, 1)
        self.assertTrue(sent[-1]["internet"])
        self.assertEqual(sent[-1]["gear"], [{"name": "Office printer", "online": True,
                                             "supplies": [{"name": "Black", "level": 80}], "state": "idle"}])

    def test_report_skips_printer_check_when_offline(self):
        app.GEAR_CACHE.clear()
        sent = []
        with mock.patch.object(collect, "ping", return_value=False), \
                mock.patch.object(collect, "ipp_supplies") as ipp, \
                mock.patch.object(collect, "internet_ok", return_value=False), \
                mock.patch.object(collect, "report", side_effect=lambda: {}), \
                mock.patch.object(app, "call", side_effect=lambda path, body=None: sent.append(body)):
            app.report([{"name": "Office printer", "host": "printer.local"}])
        ipp.assert_not_called()
        self.assertEqual(sent[-1]["gear"], [{"name": "Office printer", "online": False}])
        self.assertFalse(sent[-1]["internet"])


if __name__ == "__main__":
    unittest.main()

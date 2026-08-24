from __future__ import annotations

import argparse
import importlib.util
import json
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("focus_preview.py")
SPEC = importlib.util.spec_from_file_location("focus_preview", MODULE_PATH)
focus_preview = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(focus_preview)


class FakeStream:
    def __init__(self, chunks):
        self.chunks = iter(chunks)

    def read(self, _size):
        return next(self.chunks, b"")


class FocusPreviewTests(unittest.TestCase):
    def test_default_exposure_interval_and_gain(self):
        args = focus_preview.parse_args([])
        self.assertEqual(args.interval, 2.0)
        self.assertEqual(args.shutter_us, 500_000)
        self.assertEqual(args.gain, 4.0)
        self.assertEqual(args.sensor_mode, "")

    def test_command_uses_half_fps_fixed_exposure_gain_and_stdout(self):
        args = argparse.Namespace(
            interval=2.0,
            rpicam_vid="rpicam-vid",
            width=1280,
            height=960,
            shutter_us=500_000,
            gain=4.0,
            jpeg_quality=90,
            sensor_mode="1234:987:10",
        )
        command = focus_preview.build_rpicam_command(args)
        self.assertIn("mjpeg", command)
        self.assertEqual(command[command.index("--framerate") + 1], "0.5")
        self.assertEqual(command[command.index("--shutter") + 1], "500000")
        self.assertEqual(command[command.index("--gain") + 1], "4")
        self.assertEqual(command[-1], "-")

    def test_shutter_cannot_exceed_frame_interval(self):
        with self.assertRaises(SystemExit):
            focus_preview.parse_args(["--interval", "2", "--shutter-us", "2000001"])

    def test_frame_reader_handles_split_and_consecutive_jpegs(self):
        first = b"\xff\xd8first\xff\xd9"
        second = b"\xff\xd8second\xff\xd9"
        source = focus_preview.MjpegFrameSource(["unused"])
        source._process = mock.Mock()
        source._process.stdout = FakeStream([b"noise\xff", b"\xd8first\xff\xd9" + second])
        source._frame_condition = threading.Condition()
        source._read_frames()
        frame, sequence, _age = source.latest()
        self.assertEqual(frame, second)
        self.assertEqual(sequence, 2)

    def test_http_server_serves_both_interface_and_latest_frame(self):
        source = mock.Mock()
        source.latest.return_value = (b"\xff\xd8preview\xff\xd9", 1, 0.1)
        source.status.return_value = {
            "ok": True,
            "running": True,
            "sequence": 1,
            "frame_age_sec": 0.1,
            "error": "",
        }
        server = focus_preview.FocusHTTPServer(("127.0.0.1", 0), source, 2.0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with urllib.request.urlopen(base_url + "/", timeout=2) as response:
                html = response.read().decode("utf-8")
            self.assertIn('id="overview"', html)
            self.assertIn('id="zoom"', html)
            self.assertIn("const intervalMs = 2000", html)
            with urllib.request.urlopen(base_url + "/frame.jpg", timeout=2) as response:
                self.assertEqual(response.read(), b"\xff\xd8preview\xff\xd9")
                self.assertEqual(response.headers.get_content_type(), "image/jpeg")
            with urllib.request.urlopen(base_url + "/status", timeout=2) as response:
                self.assertTrue(json.load(response)["ok"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    @mock.patch.object(focus_preview.subprocess, "run")
    def test_active_service_is_detected(self, run_mock):
        run_mock.return_value.returncode = 0
        self.assertTrue(focus_preview.service_is_active("estacion-allsky.service"))
        with self.assertRaises(focus_preview.FocusPreviewError) as context:
            focus_preview.require_service_stopped("estacion-allsky.service")
        self.assertIn("sudo systemctl stop estacion-allsky.service", str(context.exception))


if __name__ == "__main__":
    unittest.main()

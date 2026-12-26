import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from backend.core import mp4_recovery as recovery
from backend.core import tg_media_library as library


class TestRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = library.Config(root=self.root)
        self.src = self.root / "source.mp4"

    def video(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg required")
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=12",
                "-t",
                "5",
                "-c:v",
                "libx264",
                "-g",
                "6",
                "-pix_fmt",
                "yuv420p",
                str(self.src),
            ],
            check=True,
        )
        return bytearray(self.src.read_bytes())

    def check_recovery(self, data):
        self.src.write_bytes(data)
        stamp = self.src.stat().st_mtime_ns
        row = library.extract_one_media_frame_job(self.cfg, self.src, 3)
        self.assertEqual(row["error"], "")
        self.assertEqual(row["recovery"], "mp4_avc")
        self.assertEqual(self.src.read_bytes(), data)
        self.assertEqual(self.src.stat().st_mtime_ns, stamp)
        frames = row["frames"].split("|")
        times = list(map(float, row["frame_times"].split("|")))
        self.assertEqual(len(set(frames)), 3)
        self.assertEqual(len(times), 3)
        self.assertEqual(times, sorted(times))
        for p in frames + [row["contact_sheet"]]:
            with Image.open(self.root / p) as image:
                image.verify()
        return row

    def test_wrong_mdat_and_invalid_leading_packets(self):
        data = self.video()
        i = data.index(b"mdat")
        data[i - 4 : i] = (len(data) + 100).to_bytes(4, "big")
        data[i + 4 : i + 9000] = bytes(8996)
        row = self.check_recovery(data)
        self.assertGreater(float(row["frame_times"].split("|")[0]), 0)

    def test_zeroed_prefix(self):
        data = self.video()
        data[:16384] = bytes(16384)
        self.check_recovery(data)

    def test_normal_video_never_enters_recovery(self):
        self.video()
        with mock.patch.object(recovery, "recover_frames") as fallback:
            row = library.extract_one_media_frame_job(self.cfg, self.src, 3)
            self.assertTrue(row["frames"])
            self.assertFalse(row["recovery"])
            fallback.assert_not_called()

    def test_bad_index_or_oversize_not_decoded(self):
        data = bytes(100) + b"moov" + bytes(4) + b"mvhd"
        self.src.write_bytes(data)
        with mock.patch.object(recovery, "_keyframes") as probe:
            self.assertEqual(recovery.recover_frames(self.src, self.root), [])
            with mock.patch.object(recovery, "MAX_FILE", 60):
                self.assertEqual(recovery.recover_frames(self.src, self.root), [])
            self.assertEqual(recovery.recover_frames(self.src, self.root, lambda: True), [])
            probe.assert_not_called()
            self.assertEqual(self.src.read_bytes(), data)
            self.assertFalse(list(self.root.glob("*.jpg")))

    def test_failed_probe_and_corrupt_sample(self):
        self.assertIsNone(recovery._sample(b"\0\0\0\5\x65", True))
        self.assertIsNone(recovery._sample(b"\0\0\0\1\x61", True))
        data = self.video()
        data[:16384] = bytes(16384)
        self.src.write_bytes(data)
        with mock.patch.object(recovery, "_keyframes", side_effect=subprocess.TimeoutExpired("ffprobe", 20)):
            self.assertFalse(recovery.recover_frames(self.src, self.root))
        self.assertFalse(list(self.root.glob("*.jpg")))

    def test_retry_keeps_unrelated_failure(self):
        self.cfg.manifests.mkdir()
        paths = ["a.mp4", "b.mp4"]
        for path in paths:
            (self.root / path).touch()
        library.write_frame_index(self.cfg, [{"media_path": p, "error": "no_frames"} for p in paths])
        library.write_frame_index(
            self.cfg, [{"media_path": "b.mp4", "frames": "recovered_42.jpg", "recovery": "mp4_avc"}]
        )

        def errors():
            return list(library.dict_rows_from_csv(self.cfg.manifests / "frame_errors.csv"))

        self.assertEqual([row["media_path"] for row in errors()], ["a.mp4"])
        library.write_frame_index(self.cfg, [{"media_path": "a.mp4", "frames": "frame_01.jpg"}])
        self.assertEqual(errors(), [])
        self.assertEqual(
            list(library.dict_rows_from_csv(self.cfg.manifests / "frame_index.csv"))[1]["recovery"], "mp4_avc"
        )

    def test_keyframes_falls_back_to_dts_and_skips_na_timestamps(self):
        copy = self.root / "probe.mp4"
        valid_idr = b"\0\0\0\5\x65abcd"
        copy.write_bytes(valid_idr)
        stdout = (
            b"pos=0|size=9|flags=K__|pts_time=N/A|dts_time=N/A\n"
            b"pos=0|size=9|flags=K__|pts_time=N/A|dts_time=2.5\n"
            b"pos=0|size=9|flags=K__|pts_time=5.0|dts_time=4.5\n"
        )
        fake_proc = subprocess.CompletedProcess(args=["ffprobe"], returncode=0, stdout=stdout)
        with mock.patch.object(recovery.subprocess, "run", return_value=fake_proc):
            keys = recovery._keyframes(copy, len(valid_idr))
        self.assertEqual(keys, [(2.5, 0, 9), (5.0, 0, 9)])

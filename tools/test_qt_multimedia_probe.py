"""Synthetic checks for the isolated Qt Multimedia feasibility probe."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from collections import deque
import unittest

from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtWidgets import QApplication

from qt_multimedia_probe import device_key, frame_to_owned_bgr, select_device
from qt_multimedia_benchmark import LatestFrame, gap_summary


class DummyDevice:
    def __init__(self, raw):
        self.raw = raw

    def id(self):
        return self.raw

    def description(self):
        return 'Same camera name'


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_bgr_conversion_is_independently_owned(self):
        image = QImage(2, 1, QImage.Format.Format_RGB32)
        image.setPixel(0, 0, 0xffff0000)
        image.setPixel(1, 0, 0xff0000ff)
        result = frame_to_owned_bgr(QVideoFrame(image))
        self.assertEqual(result.tolist(), [[[0, 0, 255], [255, 0, 0]]])
        image.setPixel(0, 0, 0xff00ff00)
        self.assertEqual(result[0, 0].tolist(), [0, 0, 255])
        self.assertTrue(result.flags.owndata)

    def test_padded_image_stride_is_removed(self):
        image = QImage(1, 2, QImage.Format.Format_RGB32)
        image.setPixel(0, 0, 0xff0000ff)
        image.setPixel(0, 1, 0xffff0000)
        result = frame_to_owned_bgr(QVideoFrame(image))
        self.assertEqual(result.shape, (2, 1, 3))
        self.assertEqual(result.tolist(), [[[255, 0, 0]], [[0, 0, 255]]])

    def test_duplicate_names_resolve_by_identifier_only(self):
        first, second = DummyDevice(b'first'), DummyDevice(b'second')
        self.assertIs(select_device([first, second], device_key(b'second')), second)
        self.assertIs(select_device([second, first], device_key(b'second')), second)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            select_device([first, DummyDevice(b'first')], device_key(b'first'))

    def test_missing_device_and_single_slot_buffer(self):
        with self.assertRaisesRegex(ValueError, 'missing'):
            select_device([DummyDevice(b'first')], device_key(b'absent'))
        pending = deque(maxlen=1)
        pending.extend((1, 2, 3))
        self.assertEqual(list(pending), [3])

    def test_comparable_buffer_counts_replacements(self):
        latest = LatestFrame()
        latest.put(1)
        latest.put(2)
        self.assertEqual(latest.replacements, 1)
        self.assertEqual(latest.take(), 2)
        self.assertIsNone(latest.take())
        latest.put(3)
        self.assertEqual(latest.take(), 3)
        self.assertEqual(latest.replacements, 1)

    def test_gap_summary_distinguishes_stalls(self):
        self.assertEqual(gap_summary([1.0, 1.03, 1.35]),
                         {'max_gap_ms': 320.0, 'gaps_over_250ms': 1})


if __name__ == '__main__':
    unittest.main()

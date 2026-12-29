"""Isolated P6A camera probe. Run with the matching PySide6 Addons environment.

This is a development tool, not a production camera backend. Device identifiers
are hashed in output so diagnostic files do not disclose Windows device paths.
"""
from __future__ import annotations

import argparse
from collections import deque
import ctypes
import gc
import hashlib
import json
import os
import time

import numpy as np
from PySide6.QtCore import QTimer, Qt, qVersion
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtMultimedia import (QCamera, QMediaCaptureSession, QMediaDevices,
                                  QVideoFrame, QVideoFrameFormat, QVideoSink)
from PySide6.QtWidgets import QApplication, QLabel


def device_key(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:16]


def working_set_bytes():
    class Counters(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong),
                    ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = ctypes.c_void_p
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    if not get_memory(process(), ctypes.byref(counters), counters.cb):
        raise OSError('GetProcessMemoryInfo failed')
    return counters.WorkingSetSize


def loaded_media_plugins():
    module = ctypes.windll.kernel32.GetModuleHandleW
    module.argtypes = [ctypes.c_wchar_p]
    module.restype = ctypes.c_void_p
    return [name for name in ('ffmpegmediaplugin.dll', 'windowsmediaplugin.dll')
            if module(name)]


def camera_devices():
    return list(QMediaDevices.videoInputs())


def select_device(devices, key: str):
    matches = [device for device in devices if device_key(bytes(device.id())) == key]
    if len(matches) != 1:
        raise ValueError(f"camera identifier is {'missing' if not matches else 'ambiguous'}")
    return matches[0]


def describe_devices(devices, details=False):
    output = []
    for device in devices:
        formats = [{
            'width': fmt.resolution().width(), 'height': fmt.resolution().height(),
            'min_fps': fmt.minFrameRate(), 'max_fps': fmt.maxFrameRate(),
            'pixel_format': fmt.pixelFormat().name,
        } for fmt in device.videoFormats()]
        item = {'description': device.description(),
                'id_hash': device_key(bytes(device.id())),
                'id_length': len(bytes(device.id())),
                'format_count': len(formats),
                'sizes': sorted({(fmt['width'], fmt['height']) for fmt in formats}),
                'pixel_formats': sorted({fmt['pixel_format'] for fmt in formats}),
                'fps_range': [min((fmt['min_fps'] for fmt in formats),default=None),
                              max((fmt['max_fps'] for fmt in formats),default=None)]}
        if details:
            item['formats'] = formats
        output.append(item)
    return output


def frame_to_owned_bgr(frame: QVideoFrame) -> np.ndarray:
    image = frame.toImage()
    jpeg_detail = ''
    if image.isNull() and frame.pixelFormat() == QVideoFrameFormat.PixelFormat.Format_Jpeg:
        if not frame.map(QVideoFrame.MapMode.ReadOnly):
            raise ValueError('JPEG QVideoFrame could not be mapped')
        try:
            encoded = bytes(frame.bits(0)[:frame.mappedBytes(0)])
        finally:
            frame.unmap()
        image = QImage.fromData(encoded, 'JPEG')
        jpeg_detail = (f' (JPEG mapped {len(encoded)} bytes, prefix {encoded[:4].hex()}, '
                       f'SOI {encoded.find(bytes((255, 216)))}, '
                       f'EOI {encoded.rfind(bytes((255, 217)))})')
    if image.isNull():
        raise ValueError('QVideoFrame could not be converted to an image'
                         + jpeg_detail)
    image = image.convertToFormat(QImage.Format.Format_BGR888)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    rows = np.frombuffer(image.constBits(), dtype=np.uint8,
                         count=image.sizeInBytes()).reshape(height, stride)
    # copy() is essential: QImage/QVideoFrame memory may be released or reused
    # immediately after this callback returns.
    return rows[:, :width * 3].reshape(height, width, 3).copy()


def self_test():
    class DummyDevice:
        def __init__(self, raw): self.raw = raw
        def id(self): return self.raw
        def description(self): return 'Duplicate name'
    duplicates = [DummyDevice(b'first'), DummyDevice(b'second')]
    assert select_device(duplicates, device_key(b'second')) is duplicates[1]
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.setPixel(0, 0, 0xffff0000)
    image.setPixel(1, 0, 0xff0000ff)
    frame = QVideoFrame(image)
    bgr = frame_to_owned_bgr(frame)
    assert bgr.shape == (1, 2, 3)
    assert bgr.tolist() == [[[0, 0, 255], [255, 0, 0]]]
    image.setPixel(0, 0, 0xff00ff00)
    assert bgr[0, 0].tolist() == [0, 0, 255]
    newest = deque(maxlen=1)
    for value in range(3):
        newest.append(value)
    assert list(newest) == [2]
    try:
        select_device([], 'missing')
    except ValueError:
        missing_rejected = True
    else:
        missing_rejected = False
    assert missing_rejected
    return {'owned_bgr': True, 'bounded_buffer': True,
            'missing_device_rejected': True, 'duplicate_names_resolved_by_id': True}


def qt_capture(app, key: str, seconds: float, size: tuple[int, int] | None,
               requested_fps: float | None):
    device = select_device(camera_devices(), key)
    formats = device.videoFormats()
    candidates = [fmt for fmt in formats if size is None or
                  (fmt.resolution().width(), fmt.resolution().height()) == size]
    if requested_fps is not None:
        candidates = [fmt for fmt in candidates if fmt.minFrameRate() <= requested_fps <= fmt.maxFrameRate()]
    if not candidates:
        raise ValueError('requested camera format was not advertised')
    selected = max(candidates, key=lambda fmt: (fmt.resolution().width() * fmt.resolution().height(),
                                                 fmt.maxFrameRate()))
    session = QMediaCaptureSession()
    sink = QVideoSink()
    camera = QCamera(device)
    session.setCamera(camera)
    session.setVideoSink(sink)
    camera.setCameraFormat(selected)
    label = QLabel()
    label.resize(640, 480)
    label.show()
    latest = deque(maxlen=1)
    capture_times = []
    conversion_ms = []
    shapes = set()
    formats_seen = set()
    errors = []
    displayed = 0
    first_capture = None
    first_display = None
    started = time.perf_counter()
    cpu_started = time.process_time()
    memory_started = working_set_bytes()
    camera.errorOccurred.connect(lambda _code, message: errors.append(str(message)[:200]))

    def on_frame(frame):
        nonlocal first_capture
        stamp = time.perf_counter()
        try:
            converted = frame_to_owned_bgr(frame)
        except ValueError as exc:
            errors.append(str(exc))
            return
        conversion_ms.append((time.perf_counter() - stamp) * 1000)
        capture_times.append(stamp)
        shapes.add((converted.shape[1], converted.shape[0]))
        formats_seen.add(frame.pixelFormat().name)
        latest.append(converted)
        if first_capture is None:
            first_capture = stamp

    def display():
        nonlocal displayed, first_display
        if not latest:
            return
        bgr = latest.pop()
        image = QImage(bgr.data, bgr.shape[1], bgr.shape[0], bgr.strides[0],
                       QImage.Format.Format_BGR888)
        label.setPixmap(QPixmap.fromImage(image).scaled(label.size(),
                        Qt.AspectRatioMode.KeepAspectRatio))
        displayed += 1
        if first_display is None:
            first_display = time.perf_counter()

    sink.videoFrameChanged.connect(on_frame)
    timer = QTimer()
    timer.timeout.connect(display)
    timer.start(33)
    QTimer.singleShot(int(seconds * 1000), app.quit)
    camera.start()
    app.exec()
    camera.stop()
    timer.stop()
    session.setCamera(None)
    session.setVideoSink(None)
    label.close()
    app.processEvents()
    ended = time.perf_counter()
    cpu = time.process_time() - cpu_started
    if not capture_times or errors or camera.isActive():
        raise RuntimeError('Qt camera capture, conversion, or shutdown failed')
    return {
        'description': device.description(), 'id_hash': key,
        'requested': {'width': selected.resolution().width(),
                      'height': selected.resolution().height(),
                      'min_fps': selected.minFrameRate(), 'max_fps': selected.maxFrameRate(),
                      'pixel_format': selected.pixelFormat().name},
        'delivered_sizes': sorted(shapes), 'delivered_pixel_formats': sorted(formats_seen),
        'first_frame_ms': round((first_capture - started) * 1000, 2) if first_capture else None,
        'first_display_ms': round((first_display - started) * 1000, 2) if first_display else None,
        'frames': len(capture_times), 'displayed': displayed,
        'capture_fps': round((len(capture_times)-1)/(capture_times[-1]-capture_times[0]), 2)
        if len(capture_times)>1 else None,
        'conversion_mean_ms': round(sum(conversion_ms)/len(conversion_ms), 3) if conversion_ms else None,
        'conversion_max_ms': round(max(conversion_ms), 3) if conversion_ms else None,
        'cpu_seconds': round(cpu, 3), 'elapsed_seconds': round(ended-started, 3),
        'working_set_start_mb': round(memory_started/1e6, 1),
        'working_set_end_mb': round(working_set_bytes()/1e6, 1),
        'errors': errors, 'active_after_stop': camera.isActive(),
        'loaded_media_plugins': loaded_media_plugins(),
    }


def opencv_capture(app, index: int, seconds: float, width: int, height: int, fps: int,
                   preview: bool):
    import cv2
    started = time.perf_counter()
    cpu_started = time.process_time()
    memory_started = working_set_bytes()
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW, [
        cv2.CAP_PROP_FRAME_WIDTH, width, cv2.CAP_PROP_FRAME_HEIGHT, height,
        cv2.CAP_PROP_FPS, fps, cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG')])
    opened = time.perf_counter()
    count, first, first_display, displayed, sizes = 0, None, None, 0, set()
    label = QLabel() if preview else None
    if label is not None:
        label.resize(640, 480)
        label.show()
    try:
        if not cap.isOpened():
            raise RuntimeError('OpenCV DirectShow camera did not open')
        while time.perf_counter()-started < seconds:
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            now = time.perf_counter()
            if first is None:
                first = now
            count += 1
            sizes.add((frame.shape[1], frame.shape[0]))
            if label is not None:
                image = QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0],
                               QImage.Format.Format_BGR888)
                label.setPixmap(QPixmap.fromImage(image).scaled(
                    label.size(), Qt.AspectRatioMode.KeepAspectRatio))
                app.processEvents()
                displayed += 1
                if first_display is None:
                    first_display = time.perf_counter()
        if count == 0:
            raise RuntimeError('OpenCV camera delivered no frames')
        return {'requested': [width,height,fps], 'open_ms': round((opened-start)*1000,2),
                'first_frame_ms': round((first-started)*1000,2) if first else None,
                'first_display_ms': round((first_display-started)*1000,2) if first_display else None,
                'frames': count, 'displayed': displayed, 'delivered_sizes': sorted(sizes),
                'reported_fps': cap.get(cv2.CAP_PROP_FPS),
                'fourcc': int(cap.get(cv2.CAP_PROP_FOURCC)),
                'cpu_seconds': round(time.process_time()-cpu_started,3),
                'elapsed_seconds': round(time.perf_counter()-started,3),
                'working_set_start_mb': round(memory_started/1e6,1),
                'working_set_end_mb': round(working_set_bytes()/1e6,1)}
    finally:
        cap.release()
        if label is not None:
            label.close()
            app.processEvents()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('enumerate','self-test','qt','opencv','switch'))
    parser.add_argument('--id-hash')
    parser.add_argument('--switch-id-hash')
    parser.add_argument('--second-width', type=int, default=1280)
    parser.add_argument('--second-height', type=int, default=720)
    parser.add_argument('--index', type=int, default=0)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--fps', type=int, default=30)
    parser.add_argument('--seconds', type=float, default=6)
    parser.add_argument('--details', action='store_true')
    parser.add_argument('--cycles', type=int, default=1)
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    app = QApplication([])
    if args.mode == 'enumerate':
        monitor = QMediaDevices()
        changes = []
        monitor.videoInputsChanged.connect(lambda: changes.append(time.perf_counter()))
        QTimer.singleShot(1500, app.quit)
        app.exec()
        output = {'qt_version': qVersion(), 'qt_media_backend_env': os.environ.get('QT_MEDIA_BACKEND'),
                  'devices': describe_devices(camera_devices(), args.details),
                  'video_inputs_changed_count': len(changes),
                  'loaded_media_plugins': loaded_media_plugins()}
    elif args.mode == 'self-test':
        output = self_test()
    elif args.mode == 'qt':
        if not args.id_hash:
            parser.error('--id-hash is required for Qt capture')
        output = []
        for _ in range(args.cycles):
            output.append(qt_capture(app,args.id_hash,args.seconds,
                                     (args.width,args.height),args.fps))
            gc.collect()
        if args.cycles == 1:
            output = output[0]
    elif args.mode == 'switch':
        if not args.id_hash or not args.switch_id_hash:
            parser.error('switch requires --id-hash and --switch-id-hash')
        sequence = ((args.id_hash,(args.width,args.height)),
                    (args.switch_id_hash,(args.second_width,args.second_height))) * args.cycles
        output = [qt_capture(app,key,args.seconds,size,args.fps)
                  for key,size in sequence]
    else:
        output = opencv_capture(app,args.index,args.seconds,args.width,args.height,
                                args.fps,args.preview)
    print(json.dumps(output,sort_keys=True))


if __name__ == '__main__':
    main()

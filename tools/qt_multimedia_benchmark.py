"""Comparable, isolated 60-second Qt/OpenCV camera preview benchmark.

Run with the environment documented in DESIGN.md. Each backend feeds the same
one-frame buffer and 33 ms Qt rendering timer. Qt capture callbacks run on the
Qt thread; OpenCV reads on a separate thread, matching the production design.
The result reports callback delivery separately from actual rendered frames.
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
import statistics
import threading
import time

import cv2
from PySide6.QtCore import QTimer, Qt, qVersion
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
from PySide6.QtWidgets import QApplication, QLabel

from qt_multimedia_probe import (camera_devices, device_key, frame_to_owned_bgr,
                                 loaded_media_plugins, select_device, working_set_bytes)


class LatestFrame:
    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self.replacements = 0

    def put(self, frame):
        with self._lock:
            if self._frame is not None:
                self.replacements += 1
            self._frame = frame

    def take(self):
        with self._lock:
            frame, self._frame = self._frame, None
            return frame


def gap_summary(times):
    gaps = [b - a for a, b in zip(times, times[1:])]
    return {'max_gap_ms': round(max(gaps, default=0) * 1000, 2),
            'gaps_over_250ms': sum(gap > 0.25 for gap in gaps)}


def perceptual_hash(frame):
    """Coarse, non-image fingerprint for checking OpenCV index identity."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    spectrum = cv2.dct(cv2.resize(gray, (32, 32)).astype('float32'))[:8, :8]
    threshold = statistics.median(spectrum[1:, :].ravel())
    bits = ''.join('1' if value > threshold else '0' for value in spectrum.ravel())
    return f'{int(bits, 2):016x}'


def run_benchmark(app, *, backend: str, seconds: float, width: int, height: int,
                  fps: int, id_hash: str | None, opencv_index: int,
                  expect_disconnect: bool = False, pixel_format: str | None = None):
    if seconds <= 0:
        raise ValueError('seconds must be positive')
    latest = LatestFrame()
    captured_at = []
    displayed_at = []
    conversion_ms = []
    delivered_sizes = set()
    delivered_formats = set()
    errors = []
    memory_samples = []
    label = QLabel()
    label.resize(640, 480)
    label.show()
    app.processEvents()
    started = time.perf_counter()
    cpu_started = time.process_time()
    memory_samples.append((0, round(working_set_bytes() / 1e6, 1)))
    first_frame = None
    first_fingerprint = None
    tenth_fingerprint = None
    first_luma = []
    device_lost_at = None
    device_events = []
    stopping = False
    end_of_stream_frames = 0
    capture_window_started = False
    capture_details = {}
    camera = session = sink = worker = None
    stop_event = threading.Event()

    def received(frame, pixel_format, conversion=0.0):
        nonlocal first_frame, first_fingerprint, tenth_fingerprint
        now = time.perf_counter()
        if first_frame is None:
            first_frame = now
            first_fingerprint = perceptual_hash(frame)
        if len(first_luma) < 10:
            first_luma.append(round(float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()), 2))
        if len(captured_at) == 9:
            tenth_fingerprint = perceptual_hash(frame)
        captured_at.append(now)
        delivered_sizes.add((frame.shape[1], frame.shape[0]))
        delivered_formats.add(pixel_format)
        conversion_ms.append(conversion)
        latest.put(frame)

    if backend == 'qt':
        if not id_hash:
            raise ValueError('Qt capture requires --id-hash')
        device = select_device(camera_devices(), id_hash)
        formats = [fmt for fmt in device.videoFormats()
                   if (fmt.resolution().width(), fmt.resolution().height()) == (width, height)
                   and fmt.minFrameRate() <= fps <= fmt.maxFrameRate()
                   and (pixel_format is None or fmt.pixelFormat().name == pixel_format)]
        if not formats:
            raise ValueError('requested Qt camera format was not advertised')
        selected = formats[0]
        capture_details = {'description': device.description(), 'id_hash': id_hash,
                           'requested_pixel_format': selected.pixelFormat().name,
                           'format_fps_range': [selected.minFrameRate(), selected.maxFrameRate()]}
        camera, session, sink = QCamera(device), QMediaCaptureSession(), QVideoSink()
        session.setCamera(camera)
        session.setVideoSink(sink)
        camera.setCameraFormat(selected)
        camera.errorOccurred.connect(lambda _code, message: errors.append(str(message)[:160]))

        def on_qt_frame(video_frame):
            nonlocal end_of_stream_frames
            if not video_frame.isValid():
                if stopping:
                    end_of_stream_frames += 1
                    return
                errors.append(f'invalid Qt video frame at {time.perf_counter()-started:.2f}s')
                return
            before = time.perf_counter()
            try:
                frame = frame_to_owned_bgr(video_frame)
            except Exception as exc:
                errors.append(f'frame conversion: {type(exc).__name__}: {str(exc)[:120]}')
                return
            received(frame, video_frame.pixelFormat().name,
                     (time.perf_counter() - before) * 1000)

        sink.videoFrameChanged.connect(on_qt_frame)
        if expect_disconnect:
            monitor = QMediaDevices()
            def on_devices_changed():
                nonlocal device_lost_at
                current = {device_key(bytes(item.id())) for item in camera_devices()}
                device_events.append({'at_s': round(time.perf_counter()-started, 2),
                                      'selected_present': id_hash in current})
                if id_hash not in current:
                    device_lost_at = time.perf_counter()
                    app.quit()
            monitor.videoInputsChanged.connect(on_devices_changed)
    elif backend == 'opencv':
        capture_details = {'opencv_index': opencv_index,
                           'identity': 'unverified; OpenCV index is not a Qt or SetupAPI ID'}
        def read_opencv():
            cap = None
            try:
                open_started = time.perf_counter()
                cap = cv2.VideoCapture(opencv_index, cv2.CAP_DSHOW, [
                    cv2.CAP_PROP_FRAME_WIDTH, width,
                    cv2.CAP_PROP_FRAME_HEIGHT, height,
                    cv2.CAP_PROP_FPS, fps,
                    cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG')])
                capture_details['open_ms'] = round((time.perf_counter()-open_started)*1000, 2)
                if not cap.isOpened():
                    errors.append('OpenCV DirectShow failed to open')
                    return
                capture_details['fourcc'] = int(cap.get(cv2.CAP_PROP_FOURCC))
                capture_details['reported_fps'] = cap.get(cv2.CAP_PROP_FPS)
                if capture_details['fourcc'] != cv2.VideoWriter_fourcc(*'MJPG'):
                    errors.append(f'OpenCV index {opencv_index} did not negotiate MJPG; '
                                  'verify the physical camera/index mapping')
                    return
                while not stop_event.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        errors.append('OpenCV returned no frame')
                        if stop_event.wait(0.03):
                            break
                        continue
                    if frame.shape[:2] != (height, width):
                        errors.append(f'OpenCV index {opencv_index} delivered '
                                      f'{frame.shape[1]}x{frame.shape[0]} instead of '
                                      f'{width}x{height}; verify the physical camera/index mapping')
                        return
                    # OpenCV already delivers an independent BGR array.
                    received(frame, 'BGR from OpenCV')
            except Exception as exc:
                errors.append(f'OpenCV capture: {type(exc).__name__}')
            finally:
                if cap is not None:
                    cap.release()
                capture_details['released'] = True
        worker = threading.Thread(target=read_opencv, name='probe-opencv', daemon=True)
    else:
        raise ValueError('unsupported backend')

    def render():
        nonlocal capture_window_started
        if first_frame is not None and not capture_window_started:
            capture_window_started = True
            QTimer.singleShot(round(seconds * 1000), app.quit)
        frame = latest.take()
        if frame is None:
            return
        image = QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0],
                       QImage.Format.Format_BGR888)
        label.setPixmap(QPixmap.fromImage(image).scaled(
            label.size(), Qt.AspectRatioMode.KeepAspectRatio))
        displayed_at.append(time.perf_counter())
        if expect_disconnect and len(displayed_at) == 1:
            print('READY: selected camera preview rendered; unplug it now', flush=True)

    render_timer = QTimer()
    render_timer.timeout.connect(render)
    memory_timer = QTimer()
    memory_timer.timeout.connect(lambda: memory_samples.append((
        round(time.perf_counter() - started, 1), round(working_set_bytes() / 1e6, 1))))
    render_timer.start(33)
    memory_timer.start(5000)
    QTimer.singleShot(10000, lambda: app.quit() if first_frame is None else None)
    if camera is not None:
        camera.start()
    else:
        worker.start()
    app.exec()
    stop_started = time.perf_counter()
    render_timer.stop()
    memory_timer.stop()
    if camera is not None:
        stopping = True
        camera.stop()
        session.setCamera(None)
        session.setVideoSink(None)
        app.processEvents()
        capture_details['active_after_stop'] = camera.isActive()
    else:
        stop_event.set()
        worker.join(timeout=5)
        capture_details['worker_alive_after_stop'] = worker.is_alive()
    release_ms = round((time.perf_counter() - stop_started) * 1000, 2)
    label.close()
    app.processEvents()
    ended = time.perf_counter()
    memory_samples.append((round(ended-started, 1), round(working_set_bytes()/1e6, 1)))
    if (errors and not expect_disconnect) or not captured_at or not displayed_at or (
            delivered_sizes != {(width, height)}) or (
            backend == 'qt' and capture_details['active_after_stop']) or (
            backend == 'opencv' and capture_details['worker_alive_after_stop']) or (
            expect_disconnect and device_lost_at is None):
        raise RuntimeError('capture, display or release failed: ' + '; '.join(errors[:3]))
    capture_span = captured_at[-1] - captured_at[0]
    display_span = displayed_at[-1] - displayed_at[0]
    return {'backend': backend, 'qt_media_backend_env': os.environ.get('QT_MEDIA_BACKEND'),
            'loaded_media_plugins': loaded_media_plugins(),
            'requested': [width, height, fps], 'capture_window_seconds': round(capture_span, 2),
            'elapsed_seconds': round(ended - started, 2),
            'first_frame_ms': round((first_frame-started)*1000, 2),
            'first_frame_phash': first_fingerprint,
            'tenth_frame_phash': tenth_fingerprint,
            'first_10_luma': first_luma,
            'device_events': device_events,
            'device_lost_at_s': round(device_lost_at-started, 2) if device_lost_at else None,
            'camera_errors': errors,
            'end_of_stream_frames': end_of_stream_frames,
            'first_display_ms': round((displayed_at[0]-started)*1000, 2),
            'capture_frames': len(captured_at), 'displayed_frames': len(displayed_at),
            'capture_fps': round((len(captured_at)-1)/capture_span, 2) if capture_span else None,
            'rendered_fps': round((len(displayed_at)-1)/display_span, 2) if display_span else None,
            'frame_replacements': latest.replacements,
            'capture_gaps': gap_summary(captured_at), 'render_gaps': gap_summary(displayed_at),
            'conversion_mean_ms': round(statistics.mean(conversion_ms), 3),
            'conversion_max_ms': round(max(conversion_ms), 3),
            'delivered_sizes': sorted(delivered_sizes),
            'delivered_formats': sorted(delivered_formats),
            'cpu_seconds': round(time.process_time()-cpu_started, 2),
            'working_set_samples_mb': memory_samples,
            'release_ms': release_ms, 'capture_details': capture_details}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('backend', choices=('qt', 'opencv'))
    parser.add_argument('--id-hash')
    parser.add_argument('--opencv-index', type=int, default=0)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--fps', type=int, default=30)
    parser.add_argument('--seconds', type=float, default=60)
    parser.add_argument('--expect-disconnect', action='store_true')
    parser.add_argument('--pixel-format', choices=('Format_Jpeg', 'Format_NV12', 'Format_YUYV'))
    args = parser.parse_args()
    if args.expect_disconnect and args.backend != 'qt':
        parser.error('--expect-disconnect requires the Qt backend')
    app = QApplication([])
    result = run_benchmark(app, backend=args.backend, seconds=args.seconds,
                           width=args.width, height=args.height, fps=args.fps,
                           id_hash=args.id_hash, opencv_index=args.opencv_index,
                           expect_disconnect=args.expect_disconnect,
                           pixel_format=args.pixel_format)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()

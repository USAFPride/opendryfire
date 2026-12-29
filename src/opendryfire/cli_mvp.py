"""CLI commands for the MVP lock + simple drill path.

Kept separate from the large cli.py module so the new path stays reviewable.
Wired from cli.main.
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

import cv2

from .audio import ShotTimer
from .detect import LaserDetector, DetectorConfig
from .geometry import TargetFrame, frame_size_problem
from .session import ShotRecord, pair_events, PAIR_WINDOW_S
from .simple_drill import DrillProgress, parse_drill
from .target_lock import (
    TargetLock,
    lock_path,
    validate_lock_against_camera,
    validate_lock_scene,
)
from .targets import TARGETS, ScaledTarget
from .ui import draw_overlay

ROOT = Path.home() / ".dryfire"


def _load_detector() -> DetectorConfig:
    import json

    path = ROOT / "detector.json"
    if path.exists():
        return DetectorConfig.from_dict(json.loads(path.read_text(encoding="utf-8")))
    return DetectorConfig()


def cmd_lock_status(args) -> int:  # noqa: ANN001
    profile = getattr(args, "profile", "default") or "default"
    path = lock_path(profile, ROOT)
    if not path.exists():
        # Fall back to legacy calibration so existing installs still report something.
        legacy = ROOT / "calibration" / f"{profile}.json"
        if legacy.exists():
            print(f"no MVP lock at {path}")
            print(f"legacy calibration present: {legacy}")
            print("Run four-corner calibrate to create a persistent lock.")
            return 0
        print(f"no target lock at {path}")
        print("Run: dryfire calibrate  (saves lock after four-corner click)")
        return 1
    try:
        lock = TargetLock.load(path)
    except ValueError as exc:
        print(f"invalid lock file: {exc}", file=sys.stderr)
        return 1
    print(f"lock: {path}")
    print(f"  camera: {lock.camera_name}"
          + (f" (index {lock.camera_index})" if lock.camera_index is not None else ""))
    print(f"  format: {lock.width}x{lock.height}  backend={lock.backend or '?'}")
    print(f"  target: {lock.frame.target_key or '?'} scale={lock.frame.scale:g} "
          f"stand={lock.frame.stand_distance_ft:g} ft")
    print(f"  reference: {lock.frame.reference}")
    print(f"  drift signature: {'yes' if lock.frame.drift_signature else 'no'}")
    return 0


def cmd_drill(args) -> int:  # noqa: ANN001
    """Run one simple drill string against the saved lock."""
    from .cli import _open_camera, _load_detector_config  # local import avoids cycles

    try:
        drill = parse_drill(
            args.drill,
            ordered=bool(getattr(args, "ordered", False)),
            repeat=bool(getattr(args, "repeat", False)),
            delay_min_s=float(getattr(args, "delay_min", 5.0)),
            delay_max_s=float(getattr(args, "delay_max", 10.0)),
        )
    except ValueError as exc:
        print(f"drill error: {exc}", file=sys.stderr)
        return 1

    profile = getattr(args, "profile", "default") or "default"
    path = lock_path(profile, ROOT)
    if not path.exists():
        print(f"no target lock at {path}\nRun dryfire calibrate first.", file=sys.stderr)
        return 1
    try:
        lock = TargetLock.load(path)
    except ValueError as exc:
        print(f"invalid lock: {exc}", file=sys.stderr)
        return 1

    target_key = lock.frame.target_key or "uspsa"
    if target_key not in TARGETS:
        print(f"lock target {target_key!r} is not built-in", file=sys.stderr)
        return 1
    target = ScaledTarget(
        TARGETS[target_key],
        scale=lock.frame.scale or 1.0,
        stand_distance_ft=lock.frame.stand_distance_ft or 0.0,
    )

    cfg = _load_detector_config()
    print(f"drill: {drill.describe()}")
    print(f"lock:  {lock.camera_name} {lock.width}x{lock.height}")
    print(f"target: {target.describe()}")
    print("Press SPACE or ENTER to arm; ESC to quit.\n")

    rounds = 0
    try:
        with _open_camera(args) as cam:
            problems = validate_lock_against_camera(
                lock,
                camera_name=cam.name or lock.camera_name,
                width=cam.info.width,
                height=cam.info.height,
                camera_index=cam.index,
            )
            if problems:
                for p in problems:
                    print(f"  ! {p}", file=sys.stderr)
                print("Re-run dryfire calibrate.", file=sys.stderr)
                return 1

            while True:
                # Wait for start.
                armed = False
                while not armed:
                    r = cam.read()
                    if r is None:
                        continue
                    frame, _t = r
                    preview = frame.copy()
                    draw_overlay(
                        preview, lock.frame, target, [],
                        f"Drill: {drill.describe()}",
                        "SPACE/ENTER to start · ESC quit",
                    )
                    cv2.imshow("dryfire drill", preview)
                    key = cv2.waitKey(20) & 0xFF
                    if key in (27, ord("q")):
                        return 0
                    if key in (13, 10, ord(" ")):
                        armed = True

                delay = random.uniform(drill.delay_min_s, drill.delay_max_s)
                print(f"  delay {delay:.1f}s …")
                deadline = time.perf_counter() + delay
                while time.perf_counter() < deadline:
                    r = cam.read()
                    if r is None:
                        continue
                    frame, _t = r
                    remaining = max(0.0, deadline - time.perf_counter())
                    preview = frame.copy()
                    draw_overlay(
                        preview, lock.frame, target, [],
                        "Wait…",
                        f"beep in {remaining:.1f}s",
                    )
                    cv2.imshow("dryfire drill", preview)
                    if (cv2.waitKey(1) & 0xFF) in (27, ord("q")):
                        return 0

                progress = DrillProgress(drill)
                scored: list[tuple[float, float, str]] = []
                det = LaserDetector(cfg)
                timer = ShotTimer()
                # One shared beep+listen window long enough for the string.
                listen_s = max(8.0, 2.5 * drill.total_hits)
                print(f"  BEEP — {progress.status_line()}")

                # Run timer on a worker so the camera keeps draining.
                result_box: dict = {}

                def _run_timer() -> None:
                    result_box["rep"] = timer.run_rep(listen_s)

                worker = __import__("threading").Thread(target=_run_timer, daemon=True)
                worker.start()

                flashes: list[tuple[float, float, float, float, int]] = []
                t0 = time.perf_counter()
                while worker.is_alive() or time.perf_counter() - t0 < listen_s:
                    r = cam.read()
                    if r is None:
                        continue
                    frame, t = r
                    scene = validate_lock_scene(lock, frame)
                    if scene:
                        print(f"  ! {scene}")
                    shot = det.push(frame, t)
                    if shot is not None:
                        x_in, y_in = lock.frame.to_target(shot.x, shot.y)
                        zone, _pts = target.score(x_in, y_in)
                        flashes.append((shot.t_first, x_in, y_in, shot.drift, shot.frames))
                        # Provisional visual; final accept after click fusion.
                        scored.append((x_in, y_in, zone))
                    preview = frame.copy()
                    draw_overlay(
                        preview, lock.frame, target, scored,
                        progress.status_line(),
                        drill.describe(),
                    )
                    cv2.imshow("dryfire drill", preview)
                    if (cv2.waitKey(1) & 0xFF) in (27, ord("q")):
                        return 0
                    if progress.complete and not worker.is_alive():
                        break

                worker.join(timeout=1.0)
                final = det.flush()
                if final is not None:
                    x_in, y_in = lock.frame.to_target(final.x, final.y)
                    flashes.append((final.t_first, x_in, y_in, final.drift, final.frames))

                rep = result_box.get("rep")
                clicks = list(getattr(rep, "clicks", []) or [])
                if getattr(rep, "click_time", None) is not None and not clicks:
                    # ShotTimer may expose a single click_time for one-shot reps.
                    clicks = [rep.click_time]

                pairs = pair_events(flashes, clicks)
                progress = DrillProgress(drill)
                scored = []
                for flash, click in pairs:
                    if flash is None or click is None:
                        continue
                    _t, x_in, y_in, _drift, _frames = flash
                    zone, _pts = target.score(x_in, y_in)
                    ok, reason = progress.accept(zone)
                    mark = "OK" if ok else f"reject ({reason})"
                    print(f"  hit {zone:7s} ({x_in:+.2f}, {y_in:+.2f}) {mark}")
                    if ok:
                        scored.append((x_in, y_in, zone))

                print(f"  result: {progress.status_line()}")
                rounds += 1
                if not drill.repeat:
                    break
                print("  repeat armed — SPACE to go again, ESC to stop")
    finally:
        cv2.destroyAllWindows()

    print(f"\nfinished {rounds} round(s)")
    return 0

# MVP CLI wiring (apply to `src/opendryfire/cli.py`)

The modules `target_lock.py`, `simple_drill.py`, and `cli_mvp.py` are on this branch.
`cli.py` still needs these hooks so the commands are reachable.

## 1. Imports (after the geometry import block)

```python
from .target_lock import build_lock
from .cli_mvp import cmd_drill, cmd_lock_status
```

## 2. In `cmd_calibrate`, while the camera is still open, capture identity

Inside the `with _open_camera(args) as cam:` block, after a frame is obtained:

```python
        cam_name = cam.name or f"camera-{cam.index}"
        cam_index = cam.index
        cam_backend = getattr(cam.info, "backend", "") or ""
```

After `tf.save(path)`, also save the MVP lock:

```python
    try:
        mask = tf.scoring_mask(frame.shape)
        tf.drift_signature = signature(frame, mask)
    except Exception:
        tf.drift_signature = signature(frame)
    path = calibration_path(ROOT, args.profile)
    tf.save(path)

    try:
        lock = build_lock(
            tf,
            camera_name=cam_name,
            width=int(frame.shape[1]),
            height=int(frame.shape[0]),
            camera_index=cam_index,
            backend=cam_backend,
            profile=args.profile,
        )
        lock_file = lock.save(root=ROOT)
        print(f"\nSaved lock {lock_file}")
    except ValueError as exc:
        print(f"\nwarning: could not save MVP lock: {exc}")
```

(Replace the old bare `tf.drift_signature = signature(frame)` + save block.)

## 3. Subcommands in `build_parser` (before `return p`)

```python
    sp = sub.add_parser("lock-status", help="show the persistent four-corner target lock")
    sp.add_argument("--profile", default="default")
    sp.set_defaults(func=cmd_lock_status)

    sp = sub.add_parser("drill", help="run a simple drill: '3 body + 1 head'")
    camera_args(sp)
    sp.add_argument("drill", help="drill text, e.g. '3 body + 1 head'")
    sp.add_argument("--profile", default="default")
    sp.add_argument("--ordered", action="store_true", help="require listed zone order")
    sp.add_argument("--repeat", action="store_true", help="re-arm after each round")
    sp.add_argument("--delay-min", type=float, default=5.0)
    sp.add_argument("--delay-max", type=float, default=10.0)
    sp.set_defaults(func=cmd_drill)
```

## Manual acceptance checklist

1. `uv run pytest src/tests/test_target_lock.py src/tests/test_simple_drill.py -q`
2. `uv run dryfire calibrate --setup <your-setup>` → prints `Saved lock ~/.dryfire/locks/...`
3. `uv run dryfire lock-status`
4. `uv run dryfire spike` → confirm SIRT red dots are seen
5. `uv run dryfire drill "3 body + 1 head"` → SPACE, wait, beep, shoot, see zone results
6. Optional: `uv run dryfire drill "3 body + 1 head" --repeat --ordered`

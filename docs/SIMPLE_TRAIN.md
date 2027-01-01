# Simple Train page

Default training path. Not Home / Play / Settings.

## Flow

1. **Start camera** — live preview on the Train page
2. **Lock target** — click four corners (or reuse saved lock under `~/.dryfire/locks/`)
3. **Drill** — e.g. `3 body + 1 head`
4. **Start** — random 5–10 s delay → beep → laser+click fusion → results
5. Optional **Repeat**

## GUI wiring (gui.py)

1. Put **Train** first in `PAGES`:
   ```python
   PAGES = (
       ("Train", "Camera, lock target, run a simple drill."),
       ("Home", ...),
       ...
   )
   ```
2. When building pages, if `title == "Train"`:
   - create `train_preview_host`
   - `from .simple_train import build_train_panel`
   - `panel, bind = build_train_panel(page)`
   - add panel + host to layout
   - after main window init finishes: `bind(self)` and `self.navigate("train")`
3. In `_preview_page_changed`, host preview on Train when `row == PAGE_IDS["train"]`.
4. In `_consume_frame` / optical path, if `getattr(self, "_simple_train", None)`:
   - on first live frame call `set_camera_live(...)`
   - always `on_frame(frame, timestamp)`
5. When Train phase is `LOCKING`, preview clicks call `add_corner(x, y)` (same image coords as calibration).

## Manual check

```text
uv run --frozen --extra gui dryfire-gui
```

Train page → Start camera → Lock target (4 corners) → Start with `3 body + 1 head`.

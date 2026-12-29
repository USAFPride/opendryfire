# Codex brief: wire Simple Train into gui.py

Branch: `feature/mvp-target-lock-v2`
`src/opendryfire/simple_train.py` is already on the branch.

Edit **only** `src/opendryfire/gui.py` as follows. Do not refactor other pages.

## 1. Import

After the session import:

```python
from .simple_train import TrainPhase, build_train_panel
```

## 2. PAGES — Train first

```python
PAGES = (
    ("Train", "Camera, lock target, run a simple drill."),
    ("Home", "Select a target and camera, then confirm the live preview."),
    ...
)
```

## 3. Build Train page (before Home branch)

Where `if title == "Home":` currently starts, change to:

```python
            if title == "Train":
                self.train_preview_host = QWidget(page)
                self.train_preview_host.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
                train_preview_layout = QVBoxLayout(self.train_preview_host)
                train_preview_layout.setContentsMargins(0, 0, 0, 0)
                train_panel, self._bind_simple_train = build_train_panel(page)
                page_layout.addWidget(train_panel)
                page_layout.addWidget(self.train_preview_host, 3)
            elif title == "Home":
```

## 4. Default page + bind (after navigation is wired)

Replace `self.navigate("home")` with:

```python
        self.navigate("train")
        if hasattr(self, "_bind_simple_train"):
            self._bind_simple_train(self)
            if hasattr(self, "preview"):
                self.preview.point_selected.connect(self._train_point_clicked)
```

## 5. Preview host switching

In `_preview_page_changed`:

```python
        if row == PAGE_IDS.get("train"):
            host = getattr(self, "train_preview_host", None)
        elif row == PAGE_IDS["home"]:
            host = self.home_preview_host
        elif row == PAGE_IDS["play"]:
            host = self.play_preview_host
        else:
            return
        if host is None:
            return
```

## 6. Corner clicks while locking

Add method:

```python
    def _train_point_clicked(self, x: float, y: float) -> None:
        controller = getattr(self, "_simple_train", None)
        if controller is None:
            return
        if controller.state.phase != TrainPhase.LOCKING:
            return
        controller.add_corner(x, y)
```

## 7. Feed frames to the controller

In `_consume_frame`, immediately after `self.preview.set_frame(...)`:

```python
        train = getattr(self, "_simple_train", None)
        if train is not None:
            h, w = frame.shape[:2]
            cam_name = ""
            cam_index = None
            if self._worker is not None:
                cam_index = getattr(self._worker, "index", None)
            if hasattr(self, "camera_choice") and self.camera_choice.currentData() not in (None, "missing"):
                cam_name = self.camera_choice.currentText()
            elif cam_index is not None:
                cam_name = f"camera-{cam_index}"
            train.set_camera_live(
                camera_name=cam_name or "camera",
                width=w,
                height=h,
                camera_index=cam_index,
                backend=str(getattr(self._worker, "actual_backend", "") or getattr(self._worker, "backend", "") or ""),
            )
            train.on_frame(frame, time.monotonic())
            if train.state.phase == TrainPhase.LOCKING and train.state.corners:
                self.preview.set_markers(train.state.corners, (w, h))
```

## 8. Verify

```text
uv run --frozen --extra gui python -c "from opendryfire.gui import MainWindow; from opendryfire.simple_train import SimpleTrainController; print('ok')"
```

Launch:

```text
uv run --frozen --extra gui dryfire-gui
```

Expect **Train** as the first tab. Flow: Start camera → Lock target (4 corners) → Start with `3 body + 1 head`.

Commit on `feature/mvp-target-lock-v2`:
`Wire Simple Train page into GUI`

Do not push unless asked. Report diffstat.

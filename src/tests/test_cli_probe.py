from types import SimpleNamespace

from opendryfire import cli
from opendryfire.devices import IdentityStatus, VideoDevice, WindowsDiscoveryError


def test_windows_probe_shows_native_devices_separately_and_redacts_ids(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli, "list_devices", lambda: [VideoDevice(
        0, "USB Camera", backend_hint="dshow", stable_id="private-path",
        identity_status=IdentityStatus.UNVERIFIED,
    )])
    monkeypatch.setattr(cli, "enumerate_cameras", lambda _: [])
    args = SimpleNamespace(width=640, height=480, fps=30)
    assert cli.cmd_probe(args) == 1
    out = capsys.readouterr().out
    assert "native SetupAPI discovery (not OpenCV indices)" in out
    assert "USB Camera" in out
    assert "<redacted>" in out
    assert "private-path" not in out
    assert "Windows Settings" in out


def test_windows_probe_distinguishes_setupapi_error_from_empty_list(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli, "list_devices", lambda: (_ for _ in ()).throw(
        WindowsDiscoveryError("SetupDiGetClassDevsW", 5)))
    monkeypatch.setattr(cli, "enumerate_cameras", lambda _: [])
    args = SimpleNamespace(width=640, height=480, fps=30)
    cli.cmd_probe(args)
    out = capsys.readouterr().out
    assert "unavailable" in out
    assert "error 5" in out
    assert "no native camera interfaces found" not in out

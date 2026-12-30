"""scripts/screenshots/kiosk_demo_config.py: the switches the demo needs to try the kiosk page on a laptop."""

import importlib.util
from pathlib import Path

import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "screenshots" / "kiosk_demo_config.py"
spec = importlib.util.spec_from_file_location("kiosk_demo_config", SCRIPT)
kdc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kdc)  # type: ignore[union-attr]


def _demo_config(tmp_path: Path) -> Path:
    home = tmp_path / "instances" / "demo"
    home.mkdir(parents=True)
    path = home / "config.yaml"
    path.write_text(yaml.safe_dump({"media": {"enabled": False}, "app": {"enabled": True}}), encoding="utf-8")
    return path


def test_patch_turns_on_self_pairing_and_media_and_keeps_the_rest(tmp_path):
    path = _demo_config(tmp_path)
    assert kdc.patch(path) == ["kiosk.auto_pair_local", "media.enabled"]
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert cfg["kiosk"]["auto_pair_local"] is True and cfg["media"]["enabled"] is True
    assert cfg["app"] == {"enabled": True}  # untouched
    assert kdc.patch(path) == []  # idempotent


def test_main_refuses_anything_but_a_demo_instance(tmp_path, capsys):
    other = tmp_path / "instances" / "real"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("media: {enabled: false}\n", encoding="utf-8")
    assert kdc.main(["x", str(other / "config.yaml")]) == 1
    assert "refusing" in capsys.readouterr().err
    assert yaml.safe_load((other / "config.yaml").read_text(encoding="utf-8")) == {
        "media": {"enabled": False}
    }


def test_launcher_never_passes_real_credentials_or_touches_the_real_root():
    text = SCRIPT.with_name("run_kiosk_demo.sh").read_text(encoding="utf-8")
    assert 'JARVIS_ROOT="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}"' in text
    assert "unset DISCORD_TOKEN ANTHROPIC_API_KEY" in text
    assert "demo_server.py" in text and "JARVIS_DEMO=1" in text  # it only ever runs the instance "demo"
    assert "~/Jarvis/" not in text and "/Jarvis/instances" not in text.replace("$JARVIS_ROOT/instances", "")


def test_main_requires_exactly_one_path(capsys):
    assert kdc.main(["x"]) == 2
    assert kdc.main(["x", "a", "b"]) == 2

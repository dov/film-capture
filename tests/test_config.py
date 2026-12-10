import importlib

import pytest

from film_capture import config


@pytest.fixture(autouse=True)
def restore_config(monkeypatch):
    yield
    monkeypatch.undo()
    importlib.reload(config)


def reload_with(monkeypatch, tmp_path, text):
    path = tmp_path / 'config.toml'
    if text is not None:
        path.write_text(text)
    monkeypatch.setenv('FILM_CAPTURE_CONFIG', str(path))
    return importlib.reload(config)


def test_features_are_off_without_a_file(monkeypatch, tmp_path):
    cfg = reload_with(monkeypatch, tmp_path, None)
    assert cfg.MAGNIFY is False
    assert cfg.AF_METHOD is None
    assert cfg.rawprepare is None


def test_values_are_read(monkeypatch, tmp_path):
    cfg = reload_with(monkeypatch, tmp_path, '''
[camera]
magnify = true
sensor_width = 7000
sensor_height = 4000
zoom_factor = 4
af_method = "WholeAreaAF"

[darktable.rawprepare]
black_level = 512
''')
    assert cfg.MAGNIFY is True
    assert (cfg.SENSOR_W, cfg.SENSOR_H, cfg.ZOOM_FACTOR) == (7000, 4000, 4)
    assert cfg.AF_METHOD == 'WholeAreaAF'
    assert cfg.rawprepare == {'black_level': 512}

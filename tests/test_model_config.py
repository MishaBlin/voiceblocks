import pytest
from voiceblocks.model_config import resolve_model


def make_model(root, name):
    path = root / name
    for part in ('am/final.mdl', 'conf/model.conf'):
        target = path / part
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    return path


def test_default_small(tmp_path):
    path = make_model(tmp_path, 'ru-small')
    assert resolve_model({}, tmp_path) == path


def test_select_large(tmp_path):
    make_model(tmp_path, 'ru-small')
    path = make_model(tmp_path, 'ru-large')
    assert resolve_model({'model': 'ru-large'}, tmp_path) == path


@pytest.mark.parametrize('name', ['../token', '/models/ru-small', '', None, 42])
def test_invalid_name(tmp_path, name):
    with pytest.raises(ValueError, match='folder name'):
        resolve_model({'model': name}, tmp_path)


def test_missing_fails_without_fallback(tmp_path):
    make_model(tmp_path, 'ru-small')
    with pytest.raises(ValueError, match='missing or incomplete'):
        resolve_model({'model': 'ru-large'}, tmp_path)


def test_model_root_env(tmp_path, monkeypatch):
    path = make_model(tmp_path, 'ru-large')
    monkeypatch.setenv('MODEL_ROOT', str(tmp_path))
    assert resolve_model({'model': 'ru-large'}) == path

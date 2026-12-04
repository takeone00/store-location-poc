"""config/sources.yaml → 어댑터 인스턴스. 코어 모듈은 여기서만 어댑터를 얻는다."""
from __future__ import annotations

from slp.adapters import gyeonggi, production_mock
from slp.config import get_settings

_ALL = {
    name: getattr(mod, name)
    for mod in (gyeonggi, production_mock)
    for name in dir(mod)
    if name.endswith("Adapter") and not name.startswith("_")
}


def get_adapter(name: str, settings=None, **kwargs):
    settings = settings or get_settings()
    if name not in _ALL:
        raise KeyError(f"알 수 없는 어댑터: {name}. 가능: {sorted(_ALL)}")
    return _ALL[name](settings, **kwargs)


def target(role: str = "demand", settings=None, **kw):
    settings = settings or get_settings()
    return get_adapter(settings.adapters["target"][role], settings, **kw)


def features(settings=None):
    settings = settings or get_settings()
    return [get_adapter(n, settings) for n in settings.adapters["features"]]


def reference(role: str, settings=None):
    settings = settings or get_settings()
    return get_adapter(settings.adapters["reference"][role], settings)

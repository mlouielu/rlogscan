"""Where opendbc comes from: a checkout (OPENPILOT_ROOT, set_openpilot, a parent directory), else the wheel's bundle."""
import json

import pytest

import rlogscan
from rlogscan import env


@pytest.fixture
def real_root():
  """the checkout the tests run against, found before anything is patched"""
  return env.openpilot_root()


@pytest.fixture
def no_checkout(real_root, monkeypatch, tmp_path):
  """no OPENPILOT_ROOT and no checkout above this repo; a bundle, as the wheel's, in a scratch path"""
  monkeypatch.delenv("OPENPILOT_ROOT", raising=False)  # restored after, whatever set_openpilot sets
  monkeypatch.setattr(env, "REPO", tmp_path / "repo")
  monkeypatch.setattr(env, "VENDOR", tmp_path / "_vendor")
  env.openpilot_root.cache_clear()
  yield tmp_path / "_vendor"
  env.openpilot_root.cache_clear()  # back to the real checkout, once the patches are undone


def bundle(vendor):
  vendor.mkdir()
  (vendor / "opendbc.json").write_text(json.dumps({"openpilot": "v1.0", "opendbc": "66b4002800e3"}))


def test_without_a_checkout_opendbc_is_the_bundled_one(no_checkout):
  assert env.checkout() is None and env.bundled() is None
  with pytest.raises(RuntimeError, match="decoding CAN needs opendbc, which this install doesn't bundle"):
    env.opendbc_root()
  bundle(no_checkout)
  assert env.opendbc_root() == no_checkout and env.opendbc_commit() == "66b4002800e3"


def test_a_checkout_comes_first_and_a_wrong_one_is_an_error(no_checkout, real_root, monkeypatch):
  bundle(no_checkout)
  monkeypatch.setenv("OPENPILOT_ROOT", str(real_root))
  env.openpilot_root.cache_clear()
  assert env.opendbc_root() == real_root / "opendbc_repo"  # a checkout's opendbc wins over the bundle
  monkeypatch.setenv("OPENPILOT_ROOT", str(no_checkout))
  env.openpilot_root.cache_clear()
  with pytest.raises(RuntimeError, match="is not an openpilot checkout"):
    env.checkout()  # never a quiet fallback to the bundle


def test_set_openpilot_checks_the_path_and_takes_effect_at_once(no_checkout, real_root, tmp_path):
  with pytest.raises(ValueError, match="is not an openpilot checkout"):
    rlogscan.set_openpilot(tmp_path)
  assert env.checkout() is None  # looked up, and cached: set_openpilot still takes effect
  assert rlogscan.set_openpilot(real_root) == real_root and env.checkout() == real_root

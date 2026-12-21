"""rlogscan build, and rlogscan info telling whether the reader is up to date."""
import ctypes as ct

import pytest
from click.testing import CliRunner

from rlogscan import build, env, reader
from rlogscan.cli import main


def info():
  return CliRunner().invoke(main, ["info"])


def test_info_says_whether_the_reader_is_up_to_date(monkeypatch):
  result = info()
  assert result.exit_code == 0 and result.output.rstrip().endswith("up to date"), result.output
  monkeypatch.setattr(env, "reader_source_hash", lambda: "0" * 64)  # as after an edit of csrc/
  result = info()
  assert result.exit_code == 1
  assert "out of date: the reader's source (csrc/) changed since it was built" in result.output
  assert result.output.rstrip().endswith("run rlogscan build")


@pytest.mark.parametrize("shipped", [False, True])
def test_the_prebuilt_reader_is_not_out_of_date_for_another_cereal(monkeypatch, shipped):
  """one built here is tied to its checkout's cereal; the prebuilt one from PyPI reads logs of any openpilot"""
  monkeypatch.setattr(reader, "SHIPPED", shipped)
  monkeypatch.setattr(env, "cereal_hash", lambda: "f" * 64)  # as after a pull that changed cereal
  result = info()
  if shipped:
    assert reader.stale() == [] and result.exit_code == 0, result.output
    assert "up to date; the checkout's cereal isn't" in result.output
    assert "prebuilt, from the PyPI wheel" in result.output
  else:
    assert reader.stale() == [reader.cereal_differs()] and result.exit_code == 1, result.output
    assert "out of date: cereal changed since the reader was built" in result.output


@pytest.mark.parametrize("shipped", [False, True])
def test_build_compiles_in_its_hashes_and_origin(tmp_path, monkeypatch, shipped):
  """into a scratch path: the reader this process loaded, and any opendbc bundled, stay where they are"""
  out = tmp_path / "_rlog_capnp.so"
  monkeypatch.setattr(build, "OUT", out)
  monkeypatch.setattr(env, "VENDOR", tmp_path / "_vendor")
  result = CliRunner().invoke(main, ["build", *(["--shipped"] if shipped else [])])
  assert result.exit_code == 0, result.output
  assert f"built {out}" in result.stdout and not list(tmp_path.glob(".*"))  # renamed into place, nothing left over
  lib = ct.CDLL(str(out))
  for name in ("rlog_cereal_hash", "rlog_source_hash", "rlog_built_from"):
    getattr(lib, name).restype = ct.c_char_p
  assert lib.rlog_cereal_hash().decode() == env.cereal_hash()
  assert lib.rlog_source_hash().decode() == env.reader_source_hash()
  assert lib.rlog_built_from().decode() == env.describe(env.openpilot_root())
  assert lib.rlog_shipped() == int(shipped)
  if shipped:  # opendbc bundled beside it: its Python and DBCs, without tests or the safety firmware's C
    opendbc = tmp_path / "_vendor" / "opendbc"
    assert (opendbc / "__init__.py").is_file() and (opendbc / "LICENSE").is_file()
    assert list(opendbc.glob("dbc/*.dbc")) and not list(opendbc.rglob("tests")) and not list(opendbc.rglob("*.h"))
    assert env.bundled() == {"openpilot": env.describe(env.openpilot_root()),
                             "opendbc": env.git_commit(env.openpilot_root() / "opendbc_repo")}
  else:
    assert not (tmp_path / "_vendor").exists()

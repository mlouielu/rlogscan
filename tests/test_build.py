"""rlogscan build, and rlogscan info telling whether the reader is up to date."""
import ctypes as ct

from click.testing import CliRunner

from rlogscan import build, env
from rlogscan.cli import main


def test_info_says_whether_the_reader_is_up_to_date(monkeypatch):
  result = CliRunner().invoke(main, ["info"])
  assert result.exit_code == 0 and result.output.rstrip().endswith("up to date"), result.output
  monkeypatch.setattr(env, "reader_source_hash", lambda: "0" * 64)  # as after an edit of csrc/
  result = CliRunner().invoke(main, ["info"])
  assert result.exit_code == 1
  assert "out of date: the reader's source (csrc/) changed since it was built" in result.output
  assert result.output.rstrip().endswith("run rlogscan build")


def test_build_compiles_in_both_hashes(tmp_path, monkeypatch):
  """into a scratch path: the reader this process loaded stays where it is"""
  out = tmp_path / "_rlog_capnp.so"
  monkeypatch.setattr(build, "OUT", out)
  result = CliRunner().invoke(main, ["build"])
  assert result.exit_code == 0, result.output
  assert f"built {out}" in result.stdout and not list(tmp_path.glob(".*"))  # renamed into place, nothing left over
  lib = ct.CDLL(str(out))
  for name in ("rlog_cereal_hash", "rlog_source_hash"):
    getattr(lib, name).restype = ct.c_char_p
  assert lib.rlog_cereal_hash().decode() == env.cereal_hash()
  assert lib.rlog_source_hash().decode() == env.reader_source_hash()

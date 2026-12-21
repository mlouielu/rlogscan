# Which openpilot

rlogscan decodes with the DBCs and car ports of one opendbc. From PyPI, without a checkout, it is the one the wheel
bundles, openpilot v1.0's. With a checkout (`OPENPILOT_ROOT`, `rlogscan.set_openpilot(path)`, or a parent directory
that is one), it is the checkout's, and `rlogscan build` compiles the reader against its cereal. Point it at a fork and
the fork's extra signals are there; point it at upstream and they aren't. `rlogscan info` says which is in use. CI
tests against upstream [openpilot master](https://github.com/commaai/openpilot).

Against a checkout whose DBCs lack a signal:

- A query of the signal fails in one line (`no signal ...; there are ...`) that lists the ones the DBC has.
- `stopgo` drops the rows and steps it can't fill, and lists them in the page's notes (`not in the DBC: ...`). On
  upstream's `mazda_2017.dbc` that is the body's hold state and the radar's stop bits and unlatch pulse; the cards
  keep the car's own steps and the CAN rows the DBC has.
- The DBCs come from the port. Upstream's Mazda platforms select no radar DBC, so the radar's tracks need it named
  by bus: `--dbc 0=mazda_2017 --dbc 0=mazda_radar`.

The reader is built against one checkout's cereal. Pointing at another with a different schema needs a rebuild:
see [When to rebuild](install.md#when-to-rebuild).

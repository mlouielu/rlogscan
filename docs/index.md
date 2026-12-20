# rlogscan

Read openpilot rlogs fast and at scale: CAN decoded through the car's own DBCs, any openpilot message by name, over
your routes or thousands of [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) at once,
from the command line or Python.

- [Install](install.md): prerequisites, the two ways to build, and when to rebuild.
- [Command line](cli.md): reading, filtering, joining, checking and comparing, by task.
- [commaCarSegments](ccs.md): browsing and downloading the public dataset, and querying a whole platform.
- [Python](python.md): the same from Python, and how it maps from LogReader.
- [Which openpilot](openpilot.md): upstream, forks, and what happens when a DBC lacks a signal.
- [API reference](api.md): every public class and function, from their docstrings.
- [Development](development.md): tests, CI and these docs.

```{toctree}
:hidden:

install
cli
ccs
python
openpilot
api
development
```

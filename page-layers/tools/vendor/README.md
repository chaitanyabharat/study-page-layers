# Bundled minifiers

`rjsmin.py` and `rcssmin.py` are unchanged copies of [rjsmin 1.3.0](https://pypi.org/project/rjsmin/1.3.0/) and [rcssmin 1.3.0](https://pypi.org/project/rcssmin/1.3.0/) by André Malo (Apache License 2.0, see `LICENSE-rjsmin` and `LICENSE-rcssmin`), the same versions `requirements.txt` pins.

They're here so the page checks and builds give the same sizes on every editor's computer as in CI, with no `pip install`. `pl.py` uses an installed copy when there is one and falls back to these. To update: change the version in `requirements.txt`, copy the new `rjsmin.py` / `rcssmin.py` and licences from the PyPI source packages, and update this note.

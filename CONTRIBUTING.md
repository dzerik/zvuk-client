# Contributing to zvuk-client

Start with a small example of the behaviour you want. For a bug, include the
Python and package versions and the smallest failing case. English and Russian
are welcome. For sensitive reports use the [security policy](SECURITY.md).

## Local checks

Use a virtual environment with Python 3.11 or newer. From a clean checkout run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]' build twine
python tools/generate.py --check
python tools/translations.py --check
python tools/openapi.py --check
ruff check .
ruff format --check .
mypy src/zvuk_client
python -m pytest -q
python -m build
python -m twine check --strict dist/*
```

On Windows use `.venv\Scripts\Activate.ps1` in PowerShell. CI checks Python
3.11–3.14 and installs the wheel and source archive in separate environments.

## What to include

* Test the public behaviour using synthetic payloads and a mock HTTP transport.
  A test run must work offline without any account. Keep sign-in files, QR
  codes, cookies, real library exports and playable links out of fixtures.
* For GraphQL, edit the document in [operations](src/zvuk_client/operations),
  check whether the request can change account data, then run
  `python tools/generate.py`. Cover confirmation and retry behaviour for writes.
* Keep error codes stable and diagnostics free of private data. Update the
  [Russian catalogue](src/zvuk_client/locale/ru/LC_MESSAGES/zvuk_client.po)
  and run `python tools/translations.py` for user-facing messages.
* Run `python tools/openapi.py` after changing the Tiny HTTP contract or version.
* Explain the change and verification in the pull request. Update both READMEs
  and [the changelog](CHANGELOG.md) for user-visible changes. Credit sources and
  preserve applicable notices in [LICENSE](LICENSE) and [LEGAL.md](LEGAL.md).

Contribute only material you can share under the [MIT license](LICENSE).
Follow the [code of conduct](CODE_OF_CONDUCT.md).

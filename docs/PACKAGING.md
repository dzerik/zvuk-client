# Publishing and localizing zvuk-client

The package installs as `zvuk-client`, imports as `zvuk_client`, and exposes the
`zvuk-client` command. These names are defined in [pyproject.toml](../pyproject.toml).

## Requirements for this distribution

- **Metadata.** Declare a static project name and provide a version, either
  directly or through `dynamic`. The build backend must include all files
  matched by `license-files` in both archives. For this SDK that includes
  one [MIT license](../LICENSE). Both archives also ship the original copyright
  notices in [LEGAL.md](../LEGAL.md), installed as `zvuk_client/LEGAL.md`.
  [PyPA project metadata](https://packaging.python.org/en/latest/specifications/pyproject-toml/)
- **Language.** Serialized metadata uses UTF-8. English is an editorial choice.
  PyPI displays the description supplied through the project's `readme` field.
  [Core metadata](https://packaging.python.org/en/latest/specifications/core-metadata/)
  and [the PyPI README guide](https://packaging.python.org/en/latest/guides/making-a-pypi-friendly-readme/)
- **Typing.** Ship `zvuk_client/py.typed` to advertise inline types to downstream
  type checkers. This marker covers the package recursively.
  [Python typing specification](https://typing.python.org/en/latest/spec/distributing.html)

## SDK and CLI recommendations

- Keep the English README and Russian guide in sync. Declare the Python
  minimum in `requires-python`. Version classifiers help users find packages,
  while installers enforce `requires-python`.
  [PyPA metadata guide](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
- Give each client its own language selection. Use class-based
  [gettext](https://docs.python.org/3/library/gettext.html#class-based-api)
  without installing a global translator or changing the
  [process locale](https://docs.python.org/3/library/locale.html#locale.setlocale).
  Test concurrent English and Russian clients and fallback to English.
- Expose a stable error code and safe parameters. Translate the message
  when displaying it. Preserve service-provided titles and machine-readable
  JSON keys. Let an explicit CLI language override the environment. Check
  both help and invalid input because [argparse provides its own messages](https://docs.python.org/3/howto/argparse.html#how-to-translate-the-argparse-output).
- Use [module loggers](https://docs.python.org/3/howto/logging.html#configuring-logging-for-a-library).
  Leave handler configuration to the host. Keep tokens, signed URLs and
  private responses out of diagnostics.

## Release checklist

1. Run `python -m build` in a clean checkout. It [builds the wheel from the source archive](https://build.pypa.io/en/latest/how-to/basic-usage.html).
   Run [`twine check --strict dist/*`](https://twine.readthedocs.io/en/stable/#twine-check).
2. Install each archive in a separate clean environment. Run
   [`pip check`](https://pip.pypa.io/en/stable/cli/pip_check/) and
   [the installation test](../tools/check_install.py). Exercise a Russian
   error as well as a GraphQL query to catch missing package data.
3. Configure [Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
   for [publish.yml](../.github/workflows/publish.yml). Limit the required
   `id-token: write` permission to the upload job. Protect the
   [`pypi` environment](https://docs.pypi.org/trusted-publishers/security-model/)
   with reviewers and [pin actions to verified commit SHAs](https://docs.github.com/en/actions/reference/security/secure-use).
4. A [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
   leaves the name unreserved until publication. Verify installation of
   the exact version from PyPI before updating dependent applications.

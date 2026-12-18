# Getting help

Start with the [English](README.md) or [Russian](README.ru.md) guide.
Run `zvuk-client --help` for commands and `zvuk-client status` for the
credential source. Status is offline and cannot check whether a token is valid.

* If the wrong account is selected, check whether `ZVUK_TOKEN` is set and use
  the same `--profile NAME` or `--local` option that you used for login.
* If the QR code wraps, widen the UTF-8 terminal and run login again. Keep
  standard error attached to the terminal. Scan only codes you requested.
* If the service reports a device limit, manage devices through the service.
  Deleting the device ID can consume another slot.

For a reproducible client problem, open a bug report with sanitized examples.
For a security issue follow [SECURITY.md](SECURITY.md). Contact the official
service for billing, subscriptions or account recovery. This project has no
access to your account.

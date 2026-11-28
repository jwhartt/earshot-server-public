# Notification configuration

Pushover sends book request alerts from the server to the operator's Pushover account, not native Earshot iOS push notifications. Register an application at https://pushover.net/ and obtain the application API token and recipient user/group key. Set the following in the environment file used by the intended container:

```ini
PUSHOVER_TOKEN=
PUSHOVER_USER=
PUSHOVER_DEVICE=
```

Both credentials are required; either blank disables the provider. Optional device is a Pushover device name or comma-separated names. Blank sends to all eligible devices. Keep environment files mode 600 and never commit credentials. Existing deployments using PUSHOVER_TOKEN and PUSHOVER_USER need no variable rename. Recreate the container after changing its environment (restart alone does not reload env_file). Use separate test credentials or explicitly authorized test recipients in staging.

The server sends form-encoded HTTPS POST to api.pushover.net/1/messages.json with TLS verification and no redirects. It requires HTTP 200 and JSON status 1. Title and message are limited to 250 and 1024 characters. Request username, title, author, notes and configured public URL may be sent to Pushover; omit sensitive notes. Provider failures log exception type only; queue overload may skip delivery. No retries or delivery receipts are implemented. Other configured providers remain independent. Admin GET /api/notifications reports whether keys are configured, not whether delivery is working.

Test by submitting a synthetic book request in staging, confirming the alert in the Pushover app, then removing the test request if appropriate. Do not paste tokens into tickets or shell command arguments. API reference: https://pushover.net/api.

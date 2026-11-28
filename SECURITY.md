# Security policy

Earshot is a privacy-focused, self-hosted audiobook server.

## Supported versions
The latest release (currently 1.0.x) receives security fixes. Please update to the newest release before reporting a problem.

## Reporting vulnerabilities
Please do not post exploitable vulnerabilities, credentials, or private library information in public issues. Report privately using GitHub private vulnerability reporting. Include affected version, impact, reproduction steps and suggested mitigation. Do not test installations without permission.

## Deployment
Use HTTPS through a trusted reverse proxy or private network. Do not expose the raw HTTP port to the internet. Use unique administrator credentials, restrict access to the database and environment file, mount the library read-only, and maintain backups. Keep Python, FFmpeg and container images updated. Never commit live credentials, tokens or audiobook files.

Security fixes are published as new releases and noted in the [changelog](CHANGELOG.md).

# Contributing to Earshot

Earshot aims to make self-hosted audiobook listening accessible, private and community-driven.

Discuss substantial changes in an issue before implementation. Fork the repository once it is public, create a focused branch, add regression tests, and submit a pull request explaining the change, risks and verification. Use Python 3.12 for the server. Run python -m compileall -q earshot and python -m unittest discover -s tests before submitting. Build the Docker image and test against a disposable library and database when changing deployment or media behavior.

Do not include copyrighted audiobook samples, personal server URLs, credentials or customer data. Preserve API compatibility or document breaking changes. Security reports belong in the private channel described in SECURITY.md.

The maintainer reviews and merges contributions. By submitting a contribution you agree that it is licensed under the project's [MIT License](LICENSE).

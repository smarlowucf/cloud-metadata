# Provider fixtures

`tests/fixtures/<provider>/` holds the metadata responses that the provider
tests serve through the fake metadata service in `tests/conftest.py`
(`imds.add_fixture(method, url, provider, filename)`).

Rules:

- The fixtures are derived from each cloud's documentation. They are **not**
  captures from real instances. Replace them with real captures when
  instances are available, and say so in the commit message.
- Use obviously fake values (documentation addresses, `i-0123456789abcdef0`).
  Never commit real account IDs, tokens or addresses.
- One file per document, named after the document in the provider spec.
- No test may touch the network.

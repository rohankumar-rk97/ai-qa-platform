# Extra CA certificates

Drop PEM-encoded `*.crt` files here when the build or runtime network is behind a
TLS-inspecting proxy. They are installed into the container trust store at build
time and are ignored by git, because the trusted roots differ per environment.

Certificates placed here are trusted for **all** outbound TLS from the container.
Only add roots your organization already trusts on the host.

Export the roots your host trusts, for example on macOS:

```bash
security find-certificate -a -c "<ca-common-name>" -p /Library/Keychains/System.keychain \
  > docker/certs/<ca-common-name>.crt
```

On Linux, copy the relevant files out of `/usr/local/share/ca-certificates/`.

Only files ending in `.crt` are picked up by `update-ca-certificates`.

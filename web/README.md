# Signing key generator

This directory is a dependency-free static page for generating the AVB signing key used by the GitHub Actions workflows.

Open `index.html` in a modern browser, or serve this directory with any static web server. The page uses the browser Web Crypto API and does not send key material over the network.

The private output is Base64 of an unencrypted PKCS#8 PEM RSA-4096 private key. Paste it into the `AVB_PRIVATE_KEY_B64` repository secret. Keep both generated values in a secure backup and never commit the private value.

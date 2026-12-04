# Build details

This note keeps the generic implementation details out of the quick-start README.

## Inputs and source order

The build reads the Android boot header, embedded kernel configuration, Linux release, Samsung tail, and public module certificates from the supplied stock boot. Samsung source archives are applied in the order entered in the workflow. The first archive must contain a complete kernel tree; later archives may contain model files or firmware updates. Every downloaded input is recorded in `source-manifest.json` with SHA-256 data and overwrite history.

The workflow selects the BakaSU repository and revision at build time. The resolved repository, full commit, compiler archive, source packages, configuration checks, and compile reports are copied to the public artifact. Private AVB and module signing keys are never copied there.

## Kernel and boot verification

The build preserves the stock kernel release and required stock configuration. It verifies the compiled ARM64 `Image`, BakaSU symbols, module trust, Samsung tail bytes, marker alignment, original partition size, and 4 KiB file alignment before publishing an image.

The new kernel replaces the stock kernel payload. The stock header is retained with its kernel size updated, and the stock Samsung tail remains after the kernel. The complete original boot is never concatenated with the new image.

## Signed output

The normal build uses the repository `AVB_PRIVATE_KEY_B64` secret as an unencrypted RSA-4096 key and adds a `SHA256_RSA4096` AVB hash footer inside `boot.img`. It independently verifies the signed image, compresses it as `boot.img.lz4`, and packages that file as `AP_YYYYMMDD_HHMMSS.tar.md5` for Brokkr.

The AP archive contains `boot.img.lz4` and Samsung-style metadata plus an Odin MD5. The generated `BUILD.txt` and `SHA256SUMS` files record the public hashes and verification results.

## Unsigned output

The unsigned option is intentionally limited: it publishes only `boot-unsign.img`. It removes the old AVB data, preserves the Samsung tail and recovered public module certificates, and zero-fills the remaining partition space. It does not produce LZ4 or AP tar output, and it does not claim that Samsung will accept the image's new kernel.

## Scope

The workflow does not unlock a watch, update Samsung's production-signed `vbmeta`, modify vendor or system module partitions, or flash a device. A successful build and static verification do not establish real-device boot, runtime module loading, or root functionality.

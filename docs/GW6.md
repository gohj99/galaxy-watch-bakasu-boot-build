# Galaxy Watch 6

The independent `Build Galaxy Watch 6 BakaSU boot` workflow targets the kernel and boot template supplied as inputs. Its default inputs are the audited SM-R940 `R940XXS2CZF5` boot asset and the ordered Samsung source packages:

1. R930 CYK2 full source tree.
2. R940 CYK2 model overlay.
3. R940XXS2CZF5 kernel update overlay.

The default BakaSU revision is pinned to `903493e7c81f539edce1afd0e47e30176fa1d257`. The source metadata selects Clang `r450784e`; the default AOSP archive comes from `master-kernel-build-2022`, which contains that exact compiler revision. The compiler, kernel release, SoC, configuration, source overlay and archive identities are recorded in the build reports. Use a matching boot and complete source series when building another Watch6 firmware; do not use the CZF5 incremental archive by itself.

The Watch6 source tree has root-level `build.config.erd5515_*` files. The build resolves the SoC against the recovered boot configuration, keeps the complete stock kernel release, relocates `CONFIG_UNUSED_KSYMS_WHITELIST` to the source package's `gki/abi_symbollist.raw`, and checks the stock COMPAT, CFI, module versioning, module signature protection and symbol trimming settings after `olddefconfig`.

The build runs the complete `Image modules` targets, requires BakaSU symbols in the resulting kernel, verifies that the original module certificates are present in the built-in keyring, and records the generated module protection symbol sets. It compares all 176 modules extracted from the audited vendor_boot ramdisk against the newly built `Module.symvers` for vermagic release, symbol CRCs, unresolved symbols and unsigned exports of protected symbols. `data/gw6/vendor-modules.json` is the compact public ABI baseline extracted from vendor_boot; it does not contain the firmware image or module binaries. It covers the vendor-ramdisk modules only. Modules in vendor_dlkm/system_dlkm or other partitions are outside this count and remain unchecked.

The workflow keeps the existing signing behavior. Signing is the default and requires the repository `AVB_PRIVATE_KEY_B64` secret containing an RSA-4096 PEM encoded as Base64. Selecting unsigned mode is an explicit input and does not change module signing protection. The action never emits a private key.

Packaging checks the new boot against the supplied boot template: Android header version and fields, compiled uncompressed ARM64 Image, Samsung tail bytes and marker alignment, original template file size, 4 KiB file alignment, AVB footer state, and original module certificates. Output size is read from the template at runtime.

For the audited CZF5 template, the source audit reports header v4, 48 MiB and a zero GKI signature size. Replacing the kernel changes the hash recorded by Samsung's original vbmeta. A locally signed boot only proves its contents match the selected local key; it does not update Samsung's signed vbmeta or make Samsung trust that key. This workflow does not unlock, flash, or boot a watch. Successful compilation and static ABI checks do not establish real-device startup, runtime module loading, or root functionality.

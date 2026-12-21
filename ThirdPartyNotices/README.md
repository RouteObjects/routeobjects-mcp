# Third-party notices

Keep this directory with the executable and the dependency licenses in `ThirdPartyLicenses/`.
`BUILD-INFO.json` identifies the binary, toolchain and SwiftPM pins used for each archive.
To verify the files here, run `shasum -a 256 -c SHA256SUMS` from this directory.

## Code bundled by dependencies

- [Yams 6.4.1](https://github.com/jpsim/Yams/blob/ec58c1dfc0eed69642d2a68458449e72edcdcabf/CONTRIBUTING.md#L18-L31) includes libyaml 0.2.7 in `Sources/CYaml`. [libyaml-LICENSE.txt](libyaml-LICENSE.txt) preserves the [libyaml license](https://github.com/yaml/libyaml/blob/1ebd83d894d4fc476a23977e85a2164c28aadf6b/License).
- Swift Crypto 5.4.0 includes [XKCP 11297f5](https://github.com/apple/swift-crypto/blob/df01f95c89b1e93435419ed15ffd51c9d98293db/Sources/CXKCP/vendored-sources.txt). Its [Keccak implementation](https://github.com/apple/swift-crypto/blob/df01f95c89b1e93435419ed15ffd51c9d98293db/Sources/CXKCP/FIPS202-opt64/KeccakP-1600-opt64.c#L1-L15) credits Gilles Van Assche and Ronny Van Keer. [CXKCP-brg_endian-NOTICE.txt](CXKCP-brg_endian-NOTICE.txt) preserves the complete [Brian Gladman notice](https://github.com/apple/swift-crypto/blob/df01f95c89b1e93435419ed15ffd51c9d98293db/Sources/CXKCP/FIPS202-opt64/brg_endian.h#L1-L27) from the vendored header.
- Swift Crypto also includes [BoringSSL](https://github.com/apple/swift-crypto/blob/df01f95c89b1e93435419ed15ffd51c9d98293db/Sources/CCryptoBoringSSL/hash.txt). The [Apache 2.0 text for libcrypto](https://github.com/google/boringssl/blob/d6467d0883ec51ec0a1f91736b0fb45c7ae7268f/LICENSE#L1-L202) matches `ThirdPartyLicenses/swift-crypto/LICENSE.txt`. [fiat-crypto-LICENSE.txt](fiat-crypto-LICENSE.txt) preserves the separate [fiat-crypto notice](https://github.com/google/boringssl/blob/d6467d0883ec51ec0a1f91736b0fb45c7ae7268f/third_party/fiat/LICENSE) for the [listed authors](https://github.com/google/boringssl/blob/d6467d0883ec51ec0a1f91736b0fb45c7ae7268f/third_party/fiat/AUTHORS).

## Linux Swift 6.4.4 runtime

Linux builds with `--static-swift-stdlib` include Swift runtime components.
macOS builds use the system Swift runtime and frameworks. System libraries such as libcurl remain external.
The following files were verified byte for byte against the Swift 6.4.4 release sources and the indicated ICU release.

| File | Source |
| --- | --- |
| [Swift-Runtime-LICENSE.txt](Swift-Runtime-LICENSE.txt) | [Swift](https://github.com/swiftlang/swift/blob/92e53ed5986fdf5c873876b5fb2ea6e0e4143eda/LICENSE.txt), also verified against `usr/share/swift/LICENSE.txt` in the Linux x86-64 toolchain |
| [Foundation-ICU-LICENSE.md](Foundation-ICU-LICENSE.md) | [Foundation ICU](https://github.com/swiftlang/swift-foundation-icu/blob/f986d0728da0766cf81f371521b909d4a11681d2/LICENSE.md) and [Foundation](https://github.com/swiftlang/swift-foundation/blob/3b2296d9ed86ccc4e653fe8190de568d75c94b47/LICENSE.md) |
| [Foundation-NOTICE.txt](Foundation-NOTICE.txt) | [Foundation notices](https://github.com/swiftlang/swift-foundation/blob/3b2296d9ed86ccc4e653fe8190de568d75c94b47/NOTICE.txt) |
| [libdispatch-LICENSE.txt](libdispatch-LICENSE.txt) | [libdispatch](https://github.com/swiftlang/swift-corelibs-libdispatch/blob/024805abec6daa9cdda569fd736b9c7686dfd735/LICENSE) and [corelibs Foundation](https://github.com/swiftlang/swift-corelibs-foundation/blob/1d24f752ca119132ccc983faaf7006da2af9cde3/LICENSE) |
| [ICU-LICENSE.txt](ICU-LICENSE.txt) | [ICU 76.1](https://github.com/unicode-org/icu/blob/8eca245c7484ac6cc179e3e5f7c1ea7680810f39/LICENSE), identified by the [Foundation ICU version header](https://github.com/swiftlang/swift-foundation-icu/blob/f986d0728da0766cf81f371521b909d4a11681d2/icuSources/include/_foundation_unicode/uvernum.h) |

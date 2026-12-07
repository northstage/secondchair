# Packaging

Drafts for distribution packages. **Only the Homebrew formula has been built and tested so far (on a clean hosted runner)**: each needs a clean builder (Arch `devtools`
chroot, a Debian `sbuild`, a clean Apple Silicon Mac) before it is used or submitted anywhere. Issues: #9 Homebrew, #10 Debian,
#11 Arch.

| Folder | For | Status |
|---|---|---|
| `arch/PKGBUILD` | AUR, later the official repositories | draft, builds from the release tarball |
| `homebrew/secondchair.rb` | a tap (`northstage/homebrew-secondchair`) | installs and passes `brew test` on a clean hosted Apple Silicon runner (workflow `packaging`); the Python environment is created on first run |
| `debian/` | `.deb` and later Debian | skeleton, speech libraries are not packaged in Debian yet |

Source for every package is the release tarball and its `SHA256SUMS` (workflow `release.yml`, tag `vX.Y.Z`).
Update the version and the checksum in each file for every release.

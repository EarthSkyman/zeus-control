# Canonical DEB and RPM spellings for a native or cross build.
case "${TARGET_ARCH:-$(uname -m)}" in
    x86_64|amd64) TARGET_ARCH=amd64; RPM_ARCH=x86_64 ;;
    aarch64|arm64) TARGET_ARCH=arm64; RPM_ARCH=aarch64 ;;
    *) echo "Unsupported CPU. Choose amd64 or arm64." >&2; exit 1 ;;
esac
export TARGET_ARCH

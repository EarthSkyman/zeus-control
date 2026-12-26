# Staged binaries must be byte-identical to the reviewed Lightning Fork build.
%global __os_install_post %{nil}
%global debug_package %{nil}
%global _build_id_links none
Name: zeus-control
Version: 1.1.0
Release: 1
Summary: Local setup and node management for XBT CLN and LND
License: MIT AND ISC AND BSD-2-Clause AND CC0-1.0
URL: https://github.com/EarthSkyman/zeus-control
ExclusiveArch: x86_64 aarch64
AutoReqProv: no
Requires: python3 >= 3.11, libseccomp, systemd, systemd-pam, dbus, /usr/bin/age, /usr/bin/age-keygen, openssl
Requires: openssh-clients, polkit, ca-certificates, tor, xdg-utils
Requires: libpq.so.5()(64bit), libsqlite3.so.0()(64bit)
Requires: glibc, libgcc, libstdc++, openssl-libs

%description
Guided installation, recovery copies and authenticated dashboard updates
for XBT Core Lightning and Lightning Fork.

%install
cp -a "%{stage}/usr" "%{buildroot}/"

%files
%defattr(-,root,root,-)
/usr/bin/zeus-setup
/usr/bin/zeus-lncli
/usr/lib/zeus-control
/usr/lib/systemd/user/zeus-*
/usr/share/applications/zeus-control.desktop

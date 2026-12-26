"""One-shot Linux plugin worker boundary. Protocol 1 accepts only a built-in probe."""
import errno
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile

PROTOCOL = 1
REQUEST = b'{"protocol":1,"operation":"probe"}\n'
RESPONSE = b'{"protocol":1,"isolated":true}\n'
MAX_OUTPUT = 4096


def status():
    """Probe the exact installed helper. Never run an unrestricted fallback."""
    result = dict(protocol=PROTOCOL, isolated=False, executable=False, reason="probe_failed")
    if sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64"):
        return dict(result, reason="unsupported_host")
    try:
        # Anonymous regular output allows the kernel to limit total response size.
        with tempfile.TemporaryFile() as output:
            child = subprocess.run(
                ["/usr/bin/python3", "-IBS", str(Path(__file__).resolve())],
                input=REQUEST, stdout=output, stderr=subprocess.DEVNULL,
                env={}, cwd="/", close_fds=True, start_new_session=True, timeout=3,
            )
            if child.returncode == 69:
                return dict(result, reason="missing_libseccomp")
            output.seek(0)
            if child.returncode == 0 and output.read(MAX_OUTPUT + 1) == RESPONSE:
                return dict(result, isolated=True, reason="probe_passed")
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def _confine():
    import ctypes as c

    class Comparison(c.Structure):
        _fields_ = [("arg", c.c_uint), ("op", c.c_int),
                    ("a", c.c_uint64), ("b", c.c_uint64)]

    try:
        sec = c.CDLL("libseccomp.so.2")
    except OSError:
        os._exit(69)
    libc = c.CDLL(None)
    sec.seccomp_init.argtypes = [c.c_uint32]
    sec.seccomp_init.restype = c.c_void_p
    sec.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    sec.seccomp_rule_add_array.argtypes = [
        c.c_void_p, c.c_uint32, c.c_int, c.c_uint, c.POINTER(Comparison)]
    sec.seccomp_load.argtypes = [c.c_void_p]

    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
    if 0 in (*os.getresuid(), *os.getresgid(), *os.getgroups()):
        os._exit(70)
    for kind, size in ((resource.RLIMIT_AS, 96 << 20), (resource.RLIMIT_CPU, 1),
                       (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, MAX_OUTPUT),
                       (resource.RLIMIT_NOFILE, 3), (resource.RLIMIT_NPROC, 0)):
        _, hard = resource.getrlimit(kind)
        bound = size if hard == resource.RLIM_INFINITY else min(size, hard)
        resource.setrlimit(kind, (bound, bound))

    # PR_SET_DUMPABLE, PR_SET_NO_NEW_PRIVS
    if libc.prctl(4, 0, 0, 0, 0) or libc.prctl(38, 1, 0, 0, 0):
        os._exit(70)
    ctx = sec.seccomp_init(0x00050000 | errno.EPERM)  # SCMP_ACT_ERRNO
    if not ctx:
        os._exit(70)
    for name in (b"read", b"write", b"exit", b"exit_group", b"rt_sigreturn",
                 b"brk", b"munmap", b"clock_gettime", b"futex"):
        nr = sec.seccomp_syscall_resolve_name(name)
        # SCMP_CMP_EQ restricts I/O to stdin and stdout respectively.
        fd = {b"read": 0, b"write": 1}.get(name)
        cmp = c.byref(Comparison(0, 4, fd, 0)) if fd is not None else None
        if nr < 0 or sec.seccomp_rule_add_array(ctx, 0x7fff0000, nr, int(fd is not None), cmp):
            os._exit(70)
    if sec.seccomp_load(ctx):
        os._exit(70)


def _worker():
    import socket
    import stat
    if sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64") or len(sys.argv) != 1:
        os._exit(64)
    if not stat.S_ISFIFO(os.fstat(0).st_mode) or not stat.S_ISREG(os.fstat(1).st_mode):
        os._exit(64)
    _confine()
    # No package input is read before the filter is active. Check actual denials.
    for attempt in (lambda: os.open("/", os.O_RDONLY), lambda: socket.socket(socket.AF_UNIX),
                    lambda: socket.socket(socket.AF_INET), lambda: os.chdir('/')):
        try:
            attempt()
        except OSError as exc:
            if exc.errno == errno.EPERM:
                continue
        os._exit(70)
    if os.read(0, len(REQUEST)+1) != REQUEST or os.read(0, 1):
        os._exit(64)
    os._exit(0 if os.write(1, RESPONSE) == len(RESPONSE) else 70)


if __name__ == "__main__":
    try:
        _worker()
    except BaseException:
        os._exit(70)

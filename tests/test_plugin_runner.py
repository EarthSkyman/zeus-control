import subprocess
import tempfile
import unittest
from unittest.mock import patch

import plugin_runner as runner
import plugins


class WorkerTests(unittest.TestCase):
    def test_isolation(self):
        self.assertEqual(runner.status(), dict(protocol=1, isolated=True,
                                               executable=False, reason="probe_passed"))

    def test_no_execution_protocol(self):
        for body in (b"", b'{"operation":"run","protocol":1}', runner.REQUEST * 2,
                     runner.REQUEST + b"\0", b"x"*8000):
            with tempfile.TemporaryFile() as output:
                p = subprocess.run(["/usr/bin/python3","-IBS",runner.__file__],input=body,
                                   stdout=output,stderr=subprocess.PIPE,timeout=4)
                self.assertEqual(p.returncode,64)
                self.assertEqual(output.tell(),0)

    def test_no_fallback(self):
        for error in (OSError(),subprocess.TimeoutExpired("probe",3)):
            with patch.object(subprocess,"run",side_effect=error) as launch:
                self.assertFalse(runner.status()["isolated"])
                self.assertEqual(launch.call_count,1)
                self.assertEqual(launch.call_args.kwargs["env"],{})
                self.assertTrue(launch.call_args.kwargs["close_fds"])

    def test_bad_reply(self):
        def fake(*args,stdout,**kwargs):
            stdout.write(runner.RESPONSE+b"extra")
            return subprocess.CompletedProcess(args,0)
        with patch.object(subprocess,"run",side_effect=fake):
            self.assertFalse(runner.status()["isolated"])
        with patch.object(subprocess,"run",return_value=subprocess.CompletedProcess([],69)):
            self.assertEqual(runner.status()["reason"],"missing_libseccomp")

    def test_reject_executable_fields(self):
        package=plugins.decode(plugins.SEED)["packages"][0]
        for field in ("command","url","entrypoint","script","capabilities"):
            with self.assertRaises(ValueError):
                plugins.validate(dict(package,**{field:"test"}))

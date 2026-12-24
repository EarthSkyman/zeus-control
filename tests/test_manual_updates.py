"""Release discovery cannot authorize installation."""
import json
from unittest import TestCase
from unittest.mock import patch

import wizard


class ManualUpdates(TestCase):
    def test_check_does_not_apply(self):
        with patch.object(wizard, "status", return_value={}), patch.object(
            wizard.updater, "latest"
        ) as check, patch.object(wizard.updater, "apply") as apply, patch.object(
            wizard, "service"
        ) as service:
            wizard.perform({"action": "status"})
            check.assert_not_called()
            service.assert_not_called()
            wizard.perform({"action": "latest"})
            check.assert_called_once_with()
            service.assert_not_called()
            wizard.perform({"action": "automatic", "enabled": True})
            service.assert_called_with("enable", "--now", "zeus-updates.timer")
            wizard.perform({"action": "automatic", "enabled": False})
            service.assert_called_with("disable", "--now", "zeus-updates.timer")
            apply.assert_not_called()

    def test_only_explicit_confirmation(self):
        with patch.object(wizard, "status", return_value={}), patch.object(
            wizard.updater, "apply"
        ) as apply:
            request = dict(action="update", version="0.6.1-beta")
            for value in (None, False, 1, "true"):
                self.assertIn("error", json.loads(wizard.invoke(json.dumps(dict(request,confirm=value)))))
            apply.assert_not_called()
            report = dict(warnings=["pending"], blocks=[], schedules=[], digest="a"*64)
            request.update(confirm=True,digest=report["digest"])
            with patch.object(wizard.updater,"review",return_value=report):
                for value in (None, False, 1, "true"):
                    with self.assertRaises(ValueError):
                        wizard.perform(dict(request,acceptRisk=value))
                with self.assertRaises(ValueError):
                    wizard.perform(dict(request,acceptRisk=True,digest="b"*64))
                apply.assert_not_called()
                wizard.perform(dict(request,acceptRisk=True))
            apply.assert_called_once_with(request["version"], report["digest"])

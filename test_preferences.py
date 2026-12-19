import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from preferences import Preferences


class PreferenceTests(unittest.TestCase):
    @unittest.skipUnless(os.name=="nt","Windows DPAPI")
    def test_key_survives_home_only_session_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"settings.json"
            key = uuid.uuid4().hex
            Preferences(path).save({"minutes":"15"},key)
            self.assertNotIn(key,path.read_text("utf-8"))
            Preferences(path).save({"model_var":"small"})
            other = Preferences(path)
            self.assertEqual(other.key,key)
            self.assertEqual(other.data["minutes"],"15")
            other.save({},"")
            self.assertNotIn("gemini_dpapi",Preferences(path).data)

    def test_encryption_failure_keeps_previous_settings(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"settings.json"
            prefs = Preferences(path)
            prefs.save({"minutes":"12"})
            with patch("preferences._dpapi",side_effect=OSError),self.assertRaises(OSError):
                prefs.save({"minutes":"23"},"test")
            self.assertEqual(Preferences(path).data,{"minutes":"12"})

import unittest
from unittest.mock import patch
from monitor import wait

class MonitorTests(unittest.TestCase):
    @patch("monitor.inspect",return_value={"status":"RUNNING","public_ips":["192.0.2.1"]})
    def test_running(self,inspect):
        self.assertEqual(wait("DEFAULT","c","i")["status"],"RUNNING")
        inspect.assert_called_once_with("DEFAULT","c","i")
    @patch("monitor.inspect",return_value={"status":"PROVISIONING","public_ips":[]})
    def test_timeout(self,inspect):
        self.assertEqual(wait("DEFAULT","c","i",timeout=0)["status"],"PROVISIONING")

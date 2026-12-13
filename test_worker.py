import unittest
from worker import validate
class TestGuard(unittest.TestCase):
    def test_guard(self):
        c=dict(ocpus=2,memory_gb=12,boot_gb=200,verified_free_ocpu_hours=1500,verified_free_ram_hours=9000,verified_free_storage_gb=200,retry_seconds=300,max_attempts=20)
        validate(c)
        c['ocpus']=4
        with self.assertRaises(ValueError): validate(c)
    def test_unverified(self):
        c=dict(ocpus=2,memory_gb=12,boot_gb=200,verified_free_ocpu_hours=0,verified_free_ram_hours=0,verified_free_storage_gb=0,retry_seconds=300,max_attempts=20)
        with self.assertRaises(ValueError): validate(c)
    def test_nan(self):
        c=dict(ocpus=float('nan'),memory_gb=12,boot_gb=200,verified_free_ocpu_hours=1500,verified_free_ram_hours=9000,verified_free_storage_gb=200,retry_seconds=300,max_attempts=20)
        with self.assertRaises(ValueError): validate(c)
if __name__=='__main__': unittest.main()

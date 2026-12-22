import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from open_webui.utils.system_load import LoadSampler


class LoadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sampler = LoadSampler()
        self.addCleanup(self.sampler.worker.shutdown)

    async def test_shared_sample_and_expiry(self):
        with patch.object(self.sampler, 'sample', return_value={'cpu': 42}) as read:
            results = await asyncio.gather(*(self.sampler.snapshot() for _ in range(12)))
            self.assertEqual(results, [{'cpu': 42}] * 12)
            await self.sampler.snapshot()
            read.assert_called_once_with(True)
            self.sampler.started -= 2
            await self.sampler.snapshot()
            self.assertEqual(read.call_count, 2)
            read.assert_called_with(False)
            await self.sampler.snapshot(fresh=True)
            self.assertEqual(read.call_count, 3)

    async def test_driver_failure_does_not_hide_host_counters(self):
        with patch.object(self.sampler, 'gpu', side_effect=OSError()), patch(
            'psutil.virtual_memory', return_value=SimpleNamespace(total=100, available=44, percent=56)
        ):
            result = await self.sampler.snapshot()
        self.assertEqual(result['ram'], dict(total=100, used=56, free=44, percent=56))
        self.assertIsNotNone(result['cpu'])
        self.assertIsNone(result['gpu'])

    async def test_independent_sensors_and_reserved_memory(self):
        nv = self.sampler.nvml = Mock()
        nv.NVMLError = RuntimeError
        nv.nvmlDeviceGetMemoryInfo.return_value = SimpleNamespace(total=1000, used=900, free=85)
        nv.nvmlDeviceGetUtilizationRates.return_value = SimpleNamespace(gpu=0)
        nv.nvmlDeviceGetTemperature.side_effect = RuntimeError()
        nv.nvmlDeviceGetPowerUsage.return_value = 123400
        result = await self.sampler.snapshot()
        self.assertEqual(result['vram'], dict(total=1000, used=900, free=85, percent=90))
        self.assertEqual(result['gpu'], 0)
        self.assertIsNone(result['temperature'])
        self.assertEqual(result['watts'], 123.4)

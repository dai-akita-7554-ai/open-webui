"""Host counters for the single-process LAN service. No process or user data."""

import asyncio
import atexit
import time
from concurrent.futures import ThreadPoolExecutor

import psutil


class LoadSampler:
    def __init__(self):
        # psutil's nonblocking CPU baseline belongs to the calling thread.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='system-load')
        self.pending = None
        self.started = None
        self.nvml = None

    def gpu(self, result):
        if self.nvml is None:
            import pynvml

            pynvml.nvmlInit()
            self.nvml = pynvml
            atexit.register(pynvml.nvmlShutdown)
        nv = self.nvml
        device = nv.nvmlDeviceGetHandleByIndex(0)
        # Keep independent sensors usable if a driver lacks one of them.
        try:
            memory = nv.nvmlDeviceGetMemoryInfo(device, version=nv.nvmlMemory_v2)
            if memory.total:
                result['vram'] = {
                    'percent': round(memory.used * 100 / memory.total, 1),
                    'used': memory.used,
                    'total': memory.total,
                    'free': memory.free,
                }
        except nv.NVMLError:
            pass
        for name, read in (
            ('gpu', lambda: nv.nvmlDeviceGetUtilizationRates(device).gpu),
            ('temperature', lambda: nv.nvmlDeviceGetTemperature(device, nv.NVML_TEMPERATURE_GPU)),
            ('watts', lambda: round(nv.nvmlDeviceGetPowerUsage(device) / 1000, 1)),
        ):
            try:
                result[name] = read()
            except nv.NVMLError:
                pass

    def sample(self, prime):
        result = dict.fromkeys(('cpu', 'ram', 'gpu', 'vram', 'temperature', 'watts'))
        try:
            result['cpu'] = psutil.cpu_percent(interval=0.15 if prime else None)
        except (OSError, ValueError):
            pass
        try:
            ram = psutil.virtual_memory()
            result['ram'] = {
                'percent': ram.percent,
                'used': ram.total - ram.available,
                'total': ram.total,
                'free': ram.available,
            }
        except (OSError, ValueError):
            pass
        try:
            self.gpu(result)
        except Exception:
            # Missing bindings, unavailable driver or GPU reset. Retry on next sample.
            pass
        return result

    async def snapshot(self, *, fresh=False):
        # All requests run on the same event loop. Join an in-flight sample even
        # after a client times out, so a stuck driver cannot queue more work.
        now = time.monotonic()
        if self.pending is None or (self.pending.done() and (fresh or now - self.started >= 2)):
            prime = self.started is None or now - self.started > 5
            self.started = now
            self.pending = asyncio.get_running_loop().run_in_executor(self.worker, self.sample, prime)
        try:
            return await asyncio.wait_for(asyncio.shield(self.pending), timeout=1.5)
        except Exception:
            return {}


sampler = LoadSampler()

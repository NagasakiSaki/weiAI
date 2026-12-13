"""Intelligent system resource monitoring, power-aware scheduling, and dynamic worker pools (M7.1)."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
import ctypes
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import shutil
import time


@dataclass(frozen=True)
class ResourceModeSpec:
    id: str
    label: str
    max_workers: int
    reserve_ram_mib: int
    cpu_high: float
    cpu_recover: float
    battery_cap: int
    per_worker_mib: int = 820


RESOURCE_MODES: dict[str, ResourceModeSpec] = {
    "low": ResourceModeSpec("low", "低负载", max_workers=2, reserve_ram_mib=4096,
                            cpu_high=65.0, cpu_recover=50.0, battery_cap=1),
    "balanced": ResourceModeSpec("balanced", "均衡", max_workers=4, reserve_ram_mib=3072,
                                 cpu_high=85.0, cpu_recover=72.0, battery_cap=2),
    "high": ResourceModeSpec("high", "高性能", max_workers=6, reserve_ram_mib=2048,
                             cpu_high=96.0, cpu_recover=85.0, battery_cap=3),
    "unattended": ResourceModeSpec("unattended", "无人值守", max_workers=6, reserve_ram_mib=2560,
                                   cpu_high=90.0, cpu_recover=78.0, battery_cap=2),
}


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


@dataclass(frozen=True)
class ResourceSnapshot:
    cpu_percent: float
    cpu_count: int
    total_ram_mib: int
    free_ram_mib: int
    ram_percent: float
    power_state: str  # "AC", "Battery", "Unknown"
    battery_percent: int | None
    disk_free_mib: int
    timestamp: float

    def to_dict(self) -> dict:
        return asdict(self)


class SystemMonitor:
    """Samples CPU load, physical memory, power status, and disk headroom."""

    def __init__(self, disk_path: Path | str = ".") -> None:
        self.disk_path = Path(disk_path)
        self._prev_times: tuple[int, int] | None = None
        self._last_cpu: float = 0.0

    @staticmethod
    def _win_cpu_times() -> tuple[int, int] | None:
        if os.name != "nt":
            return None
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return idle.value, kernel.value + user.value
        return None

    def _sample_cpu(self) -> float:
        cur = self._win_cpu_times()
        if cur is None:
            if hasattr(os, "getloadavg"):
                try:
                    load1 = os.getloadavg()[0]
                    return round(min(100.0, 100.0 * load1 / max(1, os.cpu_count() or 1)), 1)
                except OSError:
                    return 0.0
            return 0.0
        if self._prev_times is None:
            self._prev_times = cur
            time.sleep(0.05)
            cur = self._win_cpu_times() or cur
        di = cur[0] - self._prev_times[0]
        dt = cur[1] - self._prev_times[1]
        self._prev_times = cur
        if dt > 0:
            self._last_cpu = round(max(0.0, min(100.0, 100.0 * (1.0 - di / dt))), 1)
        return self._last_cpu

    @staticmethod
    def _memory_mib() -> tuple[int, int, float]:
        if os.name == "nt":
            status = (ctypes.c_uint64 * 8)()
            status[0] = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                total = int(status[1] // (1024 * 1024))
                free = int(status[2] // (1024 * 1024))
                pct = round(100.0 * (total - free) / max(1, total), 1)
                return total, free, pct
        return 16384, 8192, 50.0

    @staticmethod
    def _power_status() -> tuple[str, int | None]:
        if os.name == "nt":
            ps = _SystemPowerStatus()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
                if ps.BatteryFlag == 128:  # No system battery
                    return "AC", None
                pct = None if ps.BatteryLifePercent == 255 else int(ps.BatteryLifePercent)
                if ps.ACLineStatus == 1:
                    return "AC", pct
                if ps.ACLineStatus == 0:
                    return "Battery", pct
        return "Unknown", None

    def snapshot(self) -> ResourceSnapshot:
        total_ram, free_ram, ram_pct = self._memory_mib()
        power_state, battery_pct = self._power_status()
        try:
            target = self.disk_path if self.disk_path.exists() else Path.cwd()
            disk_free = int(shutil.disk_usage(target).free // (1024 * 1024))
        except OSError:
            disk_free = 10240
        return ResourceSnapshot(
            cpu_percent=self._sample_cpu(),
            cpu_count=os.cpu_count() or 2,
            total_ram_mib=total_ram,
            free_ram_mib=free_ram,
            ram_percent=ram_pct,
            power_state=power_state,
            battery_percent=battery_pct,
            disk_free_mib=disk_free,
            timestamp=time.time(),
        )


def recommend_workers(
    mode: str,
    snap: ResourceSnapshot,
    active_workers: int = 0,
    max_cap: int | None = None,
) -> tuple[int, str]:
    """Compute safe target worker count and throttle reason for the current snapshot."""
    spec = RESOURCE_MODES.get(mode, RESOURCE_MODES["balanced"])
    physical_cap = max(1, snap.cpu_count // 2) if snap.cpu_count >= 4 else snap.cpu_count
    hard_cap = min(spec.max_workers, physical_cap, max_cap or spec.max_workers)
    reason = "正常"

    if snap.power_state == "Battery":
        hard_cap = min(hard_cap, spec.battery_cap)
        reason = "电池供电限流"

    # Estimate effective free RAM including memory already held by active simulator workers
    effective_free_mib = snap.free_ram_mib + active_workers * spec.per_worker_mib
    ram_cap = max(1, (effective_free_mib - spec.reserve_ram_mib) // spec.per_worker_mib)

    target = min(hard_cap, ram_cap)
    if ram_cap < hard_cap:
        reason = f"内存保护（剩余 {snap.free_ram_mib} MiB，预留 {spec.reserve_ram_mib} MiB）"

    if snap.free_ram_mib < max(1024, spec.reserve_ram_mib // 2):
        target = min(target, 1)
        reason = f"可用内存过低（{snap.free_ram_mib} MiB），自动降至最低并发"
    elif active_workers > 0 and snap.cpu_percent >= spec.cpu_high and target > 1:
        target = min(target, max(1, active_workers - 1))
        reason = f"CPU 负载偏高（{snap.cpu_percent:.0f}%），自动降速"

    return max(1, target), reason


class ResourceScheduler:
    """Adaptive concurrency controller with scale-up hysteresis."""

    def __init__(
        self,
        mode: str = "balanced",
        monitor: SystemMonitor | None = None,
        max_workers: int | None = None,
        scale_up_cooldown: float = 10.0,
    ) -> None:
        if mode not in RESOURCE_MODES:
            mode = "balanced"
        self.mode = mode
        self.spec = RESOURCE_MODES[mode]
        self.monitor = monitor or SystemMonitor()
        self.max_workers = max_workers
        self.scale_up_cooldown = scale_up_cooldown
        self._last_scale_down = 0.0
        self._last_scale_up = 0.0
        self.last_snapshot = self.monitor.snapshot()
        self.target_workers, self.reason = recommend_workers(
            self.mode, self.last_snapshot, active_workers=0, max_cap=self.max_workers
        )

    def update(self, active_workers: int) -> tuple[int, ResourceSnapshot, str]:
        snap = self.monitor.snapshot()
        self.last_snapshot = snap
        desired, reason = recommend_workers(
            self.mode, snap, active_workers=active_workers, max_cap=self.max_workers
        )
        now = time.monotonic()
        if desired < active_workers:
            self._last_scale_down = now
            self.target_workers = desired
            self.reason = reason
        elif desired > active_workers:
            # Wait for headroom to stabilize before scaling back up
            cpu_ok = snap.cpu_percent <= self.spec.cpu_recover or active_workers == 0
            if (
                cpu_ok
                and (now - self._last_scale_down >= self.scale_up_cooldown)
                and (now - self._last_scale_up >= self.scale_up_cooldown / 2)
            ):
                self._last_scale_up = now
                self.target_workers = min(desired, active_workers + 1) if active_workers > 0 else desired
                self.reason = "资源恢复，自动提升并发" if active_workers > 0 else reason
            else:
                self.target_workers = active_workers
                if not cpu_ok:
                    self.reason = f"等待 CPU 负载回落（{snap.cpu_percent:.0f}%）"
                else:
                    self.reason = "保持当前并发等待恢复窗口"
        else:
            self.target_workers = desired
            self.reason = reason
        return self.target_workers, snap, self.reason

    def status(self, active_workers: int) -> dict:
        snap = self.last_snapshot
        return {
            "mode": self.mode,
            "modeLabel": self.spec.label,
            "activeWorkers": active_workers,
            "targetWorkers": self.target_workers,
            "maxWorkers": min(self.spec.max_workers, self.max_workers or self.spec.max_workers),
            "reserveRamMib": self.spec.reserve_ram_mib,
            "throttleReason": self.reason,
            **snap.to_dict(),
        }


class DynamicWorkerPool:
    """Process pool where each slot owns one isolated worker and can scale up/down live."""

    def __init__(
        self,
        scheduler: ResourceScheduler,
        initializer,
        initargs: tuple = (),
        poll_interval: float = 1.5,
    ) -> None:
        self.scheduler = scheduler
        self.initializer = initializer
        self.initargs = initargs
        self.poll_interval = poll_interval
        self._slots: list[ProcessPoolExecutor] = []
        self._busy: dict = {}  # future -> slot

    @property
    def active_workers(self) -> int:
        return len(self._slots)

    def _spawn_slot(self) -> ProcessPoolExecutor:
        slot = ProcessPoolExecutor(max_workers=1, initializer=self.initializer, initargs=self.initargs)
        self._slots.append(slot)
        return slot

    def _retire_idle_slots(self, target: int) -> None:
        busy_slots = set(self._busy.values())
        while len(self._slots) > target:
            idle = next((s for s in reversed(self._slots) if s not in busy_slots), None)
            if idle is None:
                break
            self._slots.remove(idle)
            idle.shutdown(wait=True)

    def run_batch(
        self,
        tasks_iter,
        fn,
        stop_event,
        on_result,
        on_tick=None,
    ) -> None:
        """Execute an iterator of arg-tuples dynamically adjusting concurrency."""
        exhausted = False
        last_adjust = 0.0

        while True:
            now = time.monotonic()
            if now - last_adjust >= self.poll_interval or not self._slots:
                target, snap, reason = self.scheduler.update(len(self._slots))
                last_adjust = now
                if on_tick is not None:
                    on_tick(self.scheduler.status(len(self._slots)))
                if len(self._slots) > target:
                    self._retire_idle_slots(target)
                while len(self._slots) < target and not exhausted and not stop_event.is_set():
                    self._spawn_slot()
            else:
                target = self.scheduler.target_workers

            busy_slots = set(self._busy.values())
            if not stop_event.is_set() and not exhausted:
                for slot in list(self._slots):
                    if slot in busy_slots or len(self._busy) >= target:
                        continue
                    task = next(tasks_iter, None)
                    if task is None:
                        exhausted = True
                        break
                    fut = slot.submit(fn, *task)
                    self._busy[fut] = slot
                    busy_slots.add(slot)

            if not self._busy:
                break

            done, _ = wait(list(self._busy), timeout=self.poll_interval, return_when=FIRST_COMPLETED)
            for fut in done:
                slot = self._busy.pop(fut)
                row = fut.result()
                on_result(row)
                if len(self._slots) > self.scheduler.target_workers:
                    self._retire_idle_slots(self.scheduler.target_workers)

    def close(self) -> None:
        for slot in self._slots:
            slot.shutdown(wait=True)
        self._slots.clear()
        self._busy.clear()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

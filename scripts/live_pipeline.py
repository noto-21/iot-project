"""run the pipeline in one console; windows closes all children with the console."""

import argparse
import ctypes
import msvcrt
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = {
    "api": ["-m", "uvicorn", "backend.api.routes:app", "--host", "127.0.0.1", "--port", "8060"],
    "subscriber": ["-m", "backend.ingestion.subscriber"],
    "dashboard": ["-m", "Webpage.dashboard"],
    "publisher": ["data_source.py"],
}


def service_environment(service, real_devices=(), subscriber_id=None, local_living_room=False):
    """pass source ownership and client identity only to the service using them."""
    environment = dict(os.environ)
    if service == "publisher" and real_devices:
        environment["IOT_REAL_DEVICE_IDS"] = ",".join(real_devices)
    if service == "subscriber" and subscriber_id:
        environment["MQTT_CLIENT_ID"] = subscriber_id
    if service == "publisher" and local_living_room:
        environment["IOT_REAL_DEVICE_IDS"] = ""
        environment["IOT_LOCAL_LIVING_ROOM"] = "true"
    return environment


class BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working", ctypes.c_size_t),
        ("max_working", ctypes.c_size_t),
        ("active", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "read_ops",
            "write_ops",
            "other_ops",
            "read_bytes",
            "write_bytes",
            "other_bytes",
        )
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", BasicLimits),
        ("io", IoCounters),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process", ctypes.c_size_t),
        ("peak_job", ctypes.c_size_t),
    ]


def create_job():
    """kill background children even when the user closes the terminal window."""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    job = api.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # kill children when the last job handle closes.
    if not job or not api.SetInformationJobObject(
        job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return api, job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--services", nargs="+", choices=COMMANDS, default=list(COMMANDS))
    parser.add_argument("--duration", type=float, help="stop after a limited verification run")
    parser.add_argument("--subscriber-id", help="unique mqtt subscriber identity for this laptop")
    parser.add_argument(
        "--local-living-room",
        action="store_true",
        help="simulate living room until hardware is requested",
    )
    parser.add_argument(
        "--real-device",
        action="append",
        default=[],
        help="device id supplied by an external pi publisher",
    )
    args = parser.parse_args()
    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    # an operating-system file lock prevents a second launcher from duplicating services.
    lock = (runtime / "pipeline.lock").open("a+b")
    lock.seek(0)
    if (runtime / "pipeline.lock").stat().st_size == 0:
        lock.write(b"0")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        print("pipeline already running; close its window before restarting")
        return 1
    children, logs = {}, {}
    retries = {}
    api, job = create_job()
    try:
        print("dashboard: http://127.0.0.1:8053 | ctrl+c stops the pipeline", flush=True)

        def start_service(service):
            # only the simulator needs this setting; subscriber still accepts all four ids.
            environment = service_environment(
                service, args.real_device, args.subscriber_id, args.local_living_room
            )
            child = subprocess.Popen(
                [sys.executable, "-u", "-B", *COMMANDS[service]],
                cwd=ROOT,
                stdout=logs[service],
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env=environment,
            )
            children[service] = child
            if not api.AssignProcessToJobObject(job, wintypes.HANDLE(child._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            print(f"started {service}", flush=True)

        for service in args.services:
            # retain one log per service, including restart errors.
            logs[service] = (
                None if service == "publisher" else (runtime / f"{service}.log").open("w")
            )
            retries[service] = dict(due=None, delay=2, started=time.monotonic())
            start_service(service)
            time.sleep(1)
        started = time.monotonic()
        while args.duration is None or time.monotonic() - started < args.duration:
            for service, child in list(children.items()):
                state = retries[service]
                now = time.monotonic()

                if child.poll() is None:
                    if now - state["started"] > 60:
                        state["delay"] = 2
                    continue

                # one cloud-dependent service must not take down the ui and api.
                if state["due"] is None:
                    state["due"] = now + state["delay"]
                    print(
                        f"{service} stopped; retrying in {state['delay']}s; check .runtime logs",
                        flush=True,
                    )

                elif now >= state["due"]:
                    start_service(service)
                    state["started"] = now
                    state["due"] = None
                    state["delay"] = min(30, state["delay"] * 2)
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("stopping pipeline", flush=True)
    finally:
        # closing the job terminates every service, including after a startup failure.
        api.CloseHandle(job)
        for child in children.values():
            child.wait(timeout=10)
        for log in logs.values():
            if log:
                log.close()
        lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

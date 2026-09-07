from __future__ import annotations

import sounddevice as sd

_MME_SKIP = {"Microsoft Sound Mapper - Input", "Primary Sound Capture Driver"}


def get_input_sample_rate(device: int | None) -> int:
    """Get the device's default sample rate or fall back to 48000 Hz."""
    if device is None:
        device = sd.default.device[0]
    try:
        device_info = sd.query_devices(device)
        return int(device_info["default_samplerate"])
    except Exception:
        return 48_000


def list_input_devices() -> list[tuple[int, str]]:
    """Return (device_index, display_name) for real input devices.

    On Windows: uses MME device indices (support any sample rate via the
    Windows audio engine) but displays full names sourced from WASAPI.
    """
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()

    mme_api = next((i for i, host in enumerate(hostapis) if host["name"] == "MME"), None)
    wasapi_api = next((i for i, host in enumerate(hostapis) if host["name"] == "Windows WASAPI"), None)

    if mme_api is not None:
        mme_devices = [
            (index, device["name"])
            for index, device in enumerate(devices)
            if device["max_input_channels"] > 0
            and device["max_output_channels"] == 0
            and device["hostapi"] == mme_api
            and device["name"] not in _MME_SKIP
        ]
        if wasapi_api is not None:
            # MME truncates names; enrich with full WASAPI names via prefix match
            wasapi_names = [
                device["name"]
                for device in devices
                if device["max_input_channels"] > 0
                and device["max_output_channels"] == 0
                and device["hostapi"] == wasapi_api
            ]
            return [
                (
                    index,
                    next(
                        (
                            wasapi_name
                            for wasapi_name in wasapi_names
                            if wasapi_name.startswith(mme_name) or mme_name == wasapi_name
                        ),
                        mme_name,
                    ),
                )
                for index, mme_name in mme_devices
            ]
        return mme_devices

    # Non-Windows fallback
    return [
        (index, device["name"])
        for index, device in enumerate(devices)
        if device["max_input_channels"] > 0 and device["max_output_channels"] == 0
    ]


def device_name_to_index(name: str) -> int | None:
    """Return the sounddevice index for a device name, or None if not found."""
    return next((index for index, device_name in list_input_devices() if device_name == name), None)

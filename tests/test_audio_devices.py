from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_yapper.speech.devices import device_name_to_index, get_input_sample_rate, list_input_devices


class AudioDeviceTests(unittest.TestCase):
    @patch("quack_yapper.speech.devices.sd.query_hostapis")
    @patch("quack_yapper.speech.devices.sd.query_devices")
    def test_uses_mme_index_with_full_wasapi_display_name(self, query_devices, query_hostapis) -> None:
        query_hostapis.return_value = [{"name": "MME"}, {"name": "Windows WASAPI"}]
        query_devices.return_value = [
            {
                "name": "Headset Microphone (Arctis GameBud",
                "max_input_channels": 1,
                "max_output_channels": 0,
                "hostapi": 0,
            },
            {
                "name": "Headset Microphone (Arctis GameBuds)",
                "max_input_channels": 1,
                "max_output_channels": 0,
                "hostapi": 1,
            },
        ]

        self.assertEqual(list_input_devices(), [(0, "Headset Microphone (Arctis GameBuds)")])

    @patch("quack_yapper.speech.devices.list_input_devices")
    def test_resolves_display_name_to_capture_index(self, devices) -> None:
        devices.return_value = [(4, "Webcam"), (9, "Headset")]

        self.assertEqual(device_name_to_index("Headset"), 9)
        self.assertIsNone(device_name_to_index("Missing"))

    @patch("quack_yapper.speech.devices.sd.query_devices")
    def test_reads_device_sample_rate(self, query_devices) -> None:
        query_devices.return_value = {"default_samplerate": 44_100}

        self.assertEqual(get_input_sample_rate(3), 44_100)


if __name__ == "__main__":
    unittest.main()

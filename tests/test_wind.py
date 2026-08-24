from collections import deque
import logging
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import config
from estacion_allsky.sensors import wind


def _state(start=0.0):
    return {
        "anemometer_lock": threading.Lock(),
        "anemometer_interval_started": start,
        "anemometer_pulse_count": 0,
        "anemometer_recent_pulses": deque(),
        "anemometer_gust_pulse_count": 0,
    }


class WindCalculationsTest(unittest.TestCase):
    def test_one_closure_per_second_is_2_4_kmh(self):
        with (
            patch.object(config, "ANEMOMETER_PULSES_PER_REVOLUTION", 1),
            patch.object(config, "ANEMOMETER_CALIBRATION_FACTOR", 2.4 / 3.6),
        ):
            self.assertEqual(wind.calculate_anemometer_speed_kt(10, 10), 1)

    def test_two_closures_per_revolution_preserve_mechanical_calibration(self):
        with (
            patch.object(config, "ANEMOMETER_PULSES_PER_REVOLUTION", 2),
            patch.object(config, "ANEMOMETER_CALIBRATION_FACTOR", 2.4 / 3.6),
        ):
            self.assertEqual(wind.calculate_anemometer_speed_kt(20, 10), 1)

    def test_snapshot_returns_interval_mean_and_three_second_gust(self):
        state = _state()
        with (
            patch.object(config, "ANEMOMETER_PULSES_PER_REVOLUTION", 1),
            patch.object(config, "ANEMOMETER_CALIBRATION_FACTOR", 2.4 / 3.6),
            patch.object(config, "ANEMOMETER_GUST_WINDOW_SECONDS", 3.0),
        ):
            for instant in (1.0, 2.0, 3.0, 3.5, 3.8, 4.1):
                wind._record_anemometer_pulse(state, instant)
            result = wind._snapshot_anemometer(state, 10.0)

        self.assertEqual(result["wind_pulse_count"], 6)
        self.assertEqual(result["wind_sample_seconds"], 10.0)
        self.assertEqual(result["wind_speed_kt"], 1)
        self.assertEqual(result["wind_gust_kt"], 2)
        self.assertEqual(state["anemometer_pulse_count"], 0)

    def test_unavailable_anemometer_returns_no_override(self):
        state = {"anemometer_enabled": True, "anemometer_button": None}
        self.assertEqual(wind.read_anemometer(state, logging.getLogger("test")), {})

    def test_knots_use_half_up_integer_rounding(self):
        with (
            patch.object(config, "ANEMOMETER_PULSES_PER_REVOLUTION", 1),
            patch.object(config, "ANEMOMETER_CALIBRATION_FACTOR", 1 / 1.943844),
        ):
            self.assertEqual(wind.calculate_anemometer_speed_kt(2.49, 1), 2)
            self.assertEqual(wind.calculate_anemometer_speed_kt(2.50, 1), 3)

    def test_gpio_initialization_registers_non_blocking_callback(self):
        class FakeButton:
            def __init__(self, pin, pull_up, bounce_time):
                self.pin = pin
                self.pull_up = pull_up
                self.bounce_time = bounce_time
                self.when_pressed = None

        fake_gpiozero = SimpleNamespace(Button=FakeButton)
        with (
            patch.dict(sys.modules, {"gpiozero": fake_gpiozero}),
            patch.object(config, "WIND_SENSOR_ENABLED", True),
            patch.object(config, "ANEMOMETER_ENABLED", True),
            patch.object(config, "WIND_VANE_ENABLED", False),
            patch.object(config, "ANEMOMETER_GPIO_PIN", 17),
            patch.object(config, "ANEMOMETER_DEBOUNCE_MS", 3.0),
        ):
            state = wind.initialize_wind_sensors(logging.getLogger("test"))

        button = state["anemometer_button"]
        self.assertIsNotNone(button)
        self.assertEqual(button.pin, 17)
        self.assertEqual(button.bounce_time, 0.003)
        self.assertTrue(callable(button.when_pressed))


if __name__ == "__main__":
    unittest.main()

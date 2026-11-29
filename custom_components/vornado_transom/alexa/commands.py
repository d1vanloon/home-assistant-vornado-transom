"""Intents, the writes they produce, and the Nexus request for each write."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .models import (
    CapabilityState,
    ClimatePhase,
    FanDevice,
    TemperatureRange,
    climate_phase,
)

# Inferred. SetRangeValue's payload key matches the polled rangeValue property;
# this mutation was not captured on a Transom.
RANGE_PAYLOAD_KEY = "rangeValue"


@dataclass(frozen=True)
class TurnOn:
    """Set power on. Does not change the auto toggle."""


@dataclass(frozen=True)
class TurnOff:
    """Set power off and auto off, so the climate card leaves cool."""


@dataclass(frozen=True)
class SelectSpeed:
    """Set power on and select a discovered speed label."""

    label: str


@dataclass(frozen=True)
class SelectDirection:
    """Set airflow direction. False is forward (direct); True is reverse (exhaust)."""

    reverse: bool


@dataclass(frozen=True)
class SetHvacCool:
    """Set power on and auto on."""


@dataclass(frozen=True)
class SetHvacOff:
    """Set auto off and power off."""


@dataclass(frozen=True)
class SetHvacFanOnly:
    """Set auto off and power on."""


@dataclass(frozen=True)
class SetClimateFanMode:
    """Select a speed label while cool or fan only is active."""

    label: str


@dataclass(frozen=True)
class SetTargetTemperature:
    """Set the target temperature.

    hvac_mode is set when the climate service sent one. That mode is applied
    first. Temperature alone does not change power or auto.
    """

    value: float
    hvac_mode: str | None = None


type Intent = (
    TurnOn
    | TurnOff
    | SelectSpeed
    | SelectDirection
    | SetHvacCool
    | SetHvacOff
    | SetHvacFanOnly
    | SetClimateFanMode
    | SetTargetTemperature
)


@dataclass(frozen=True)
class PowerWrite:
    """Absolute power. No instance."""

    on: bool


@dataclass(frozen=True)
class ModeWrite:
    """Absolute ModeController value."""

    instance: str
    mode: str


@dataclass(frozen=True)
class ToggleWrite:
    """Absolute ToggleController value."""

    instance: str
    on: bool


@dataclass(frozen=True)
class RangeWrite:
    """Absolute RangeController value. Not snapped."""

    instance: str
    value: float


type FeatureWrite = PowerWrite | ModeWrite | ToggleWrite | RangeWrite


class Step(StrEnum):
    """One desired value, in the order a policy lists it.

    The step is sent when the reported value is missing or different.
    A matching value is skipped. Auto is skipped when the fan has no auto control.
    """

    POWER_ON = "power_on"
    POWER_OFF = "power_off"
    AUTO_ON = "auto_on"
    AUTO_OFF = "auto_off"
    SPEED = "speed"
    DIRECTION = "direction"
    SETPOINT = "setpoint"


@dataclass(frozen=True)
class WritePolicy:
    """Gates run before steps. Step order is send order."""

    steps: tuple[Step, ...]
    requires_climate: bool = False
    requires_direction: bool = False
    phases: frozenset[ClimatePhase] | None = None


_ACTIVE = frozenset({ClimatePhase.COOL, ClimatePhase.FAN_ONLY})
_OFF = (Step.AUTO_OFF, Step.POWER_OFF)
_COOL = (Step.POWER_ON, Step.AUTO_ON)
_FAN_ONLY = (Step.AUTO_OFF, Step.POWER_ON)

_POLICY: dict[type[Intent], WritePolicy] = {
    TurnOn: WritePolicy((Step.POWER_ON,)),
    TurnOff: WritePolicy(_OFF),
    SelectSpeed: WritePolicy((Step.POWER_ON, Step.SPEED)),
    SelectDirection: WritePolicy((Step.DIRECTION,), requires_direction=True),
    SetHvacCool: WritePolicy(_COOL, requires_climate=True),
    SetHvacOff: WritePolicy(_OFF, requires_climate=True),
    SetHvacFanOnly: WritePolicy(_FAN_ONLY, requires_climate=True),
    SetClimateFanMode: WritePolicy((Step.SPEED,), phases=_ACTIVE),
    SetTargetTemperature: WritePolicy((Step.SETPOINT,), requires_climate=True),
}


class CommandRejected(Exception):
    """The intent is invalid for this device. Nothing was sent."""


def climate_intent(hvac_mode: str) -> Intent:
    """Return the climate intent for one HVAC mode string."""
    if hvac_mode == ClimatePhase.COOL:
        return SetHvacCool()
    if hvac_mode == ClimatePhase.FAN_ONLY:
        return SetHvacFanOnly()
    if hvac_mode == ClimatePhase.OFF:
        return SetHvacOff()
    raise CommandRejected(f"Unsupported HVAC mode: {hvac_mode}")


def plan(device: FanDevice, intent: Intent) -> tuple[FeatureWrite, ...]:
    """Return the writes for one intent, in send order.

    A temperature that also names an HVAC mode applies that mode first.
    """
    if isinstance(intent, SetTargetTemperature) and intent.hvac_mode is not None:
        return plan(device, climate_intent(intent.hvac_mode)) + plan(
            device, SetTargetTemperature(intent.value)
        )
    policy = _POLICY.get(type(intent))
    if policy is None:
        raise CommandRejected(f"Unknown intent: {intent!r}")
    _reject_unless_allowed(device, policy)
    writes: list[FeatureWrite] = []
    for step in policy.steps:
        write = _step_write(device, intent, step)
        if write is not None:
            writes.append(write)
    return tuple(writes)


def _reject_unless_allowed(device: FanDevice, policy: WritePolicy) -> None:
    if policy.phases is not None and climate_phase(device) not in policy.phases:
        raise CommandRejected("Climate is off")
    if policy.requires_climate and device.controls.auto_climate is None:
        raise CommandRejected("This fan has no auto climate")
    if policy.requires_direction and device.controls.direction is None:
        raise CommandRejected("This fan does not support airflow direction")


def expected_states(writes: Iterable[FeatureWrite]) -> list[CapabilityState]:
    """Each write as the polled feature apply_fan_state should fold."""
    states: list[CapabilityState] = []
    for write in writes:
        match write:
            case PowerWrite(on):
                states.append(
                    CapabilityState(name="power", power_state="ON" if on else "OFF")
                )
            case ModeWrite(instance, mode):
                states.append(
                    CapabilityState(name="mode", instance=instance, mode_value=mode)
                )
            case ToggleWrite(instance, on):
                states.append(
                    CapabilityState(
                        name="toggle", instance=instance, toggle_enabled=on
                    )
                )
            case RangeWrite(instance, value):
                states.append(
                    CapabilityState(name="range", instance=instance, range_value=value)
                )
    return states


def feature_request(endpoint_id: str, write: FeatureWrite) -> dict[str, Any]:
    """Build one setEndpointFeatures request. The only Nexus request builder."""
    match write:
        case PowerWrite(on):
            return {
                "endpointId": endpoint_id,
                "featureName": "power",
                "featureOperationName": "turnOn" if on else "turnOff",
                "payload": {},
            }
        case ModeWrite(instance, mode):
            return {
                "endpointId": endpoint_id,
                "featureName": "mode",
                "featureOperationName": "setMode",
                "instance": instance,
                "payload": {"mode": mode},
            }
        case ToggleWrite(instance, on):
            return {
                "endpointId": endpoint_id,
                "featureName": "toggle",
                "featureOperationName": "turnOn" if on else "turnOff",
                "instance": instance,
                "payload": {},
            }
        case RangeWrite(instance, value):
            return {
                "endpointId": endpoint_id,
                "featureName": "range",
                "featureOperationName": "setRangeValue",
                "instance": instance,
                "payload": {RANGE_PAYLOAD_KEY: value},
            }
    raise TypeError(f"Unknown write: {write!r}")


def _step_write(
    device: FanDevice, intent: Intent, step: Step
) -> FeatureWrite | None:
    match step:
        case Step.POWER_ON:
            return _power_write(device, True)
        case Step.POWER_OFF:
            return _power_write(device, False)
        case Step.AUTO_ON:
            return _auto_write(device, True)
        case Step.AUTO_OFF:
            return _auto_write(device, False)
        case Step.SPEED:
            return _speed_write(device, intent)
        case Step.DIRECTION:
            return _direction_write(device, intent)
        case Step.SETPOINT:
            return _range_write(device, intent)


def _power_write(device: FanDevice, on: bool) -> PowerWrite | None:
    if device.power == ("ON" if on else "OFF"):
        return None
    return PowerWrite(on)


def _auto_write(device: FanDevice, on: bool) -> ToggleWrite | None:
    climate = device.controls.auto_climate
    if climate is None or device.auto_on is on:
        return None
    return ToggleWrite(climate.toggle_instance, on)


def _speed_write(device: FanDevice, intent: Intent) -> ModeWrite | None:
    if not isinstance(intent, (SelectSpeed, SetClimateFanMode)):
        return None
    binding = next(
        (mode for mode in device.controls.speed_modes if mode.label == intent.label),
        None,
    )
    if binding is None:
        raise CommandRejected(f"Invalid preset mode: {intent.label}")
    if device.speed_mode == binding.alexa_mode:
        return None
    return ModeWrite(binding.instance, binding.alexa_mode)


def _direction_write(device: FanDevice, intent: Intent) -> ModeWrite | None:
    if not isinstance(intent, SelectDirection):
        return None
    direction = device.controls.direction
    if direction is None:
        return None
    binding = direction.exhaust_mode if intent.reverse else direction.direct_mode
    if device.direction_mode == binding.alexa_mode:
        return None
    return ModeWrite(binding.instance, binding.alexa_mode)


def _range_write(device: FanDevice, intent: Intent) -> RangeWrite | None:
    if not isinstance(intent, SetTargetTemperature):
        return None
    climate = device.controls.auto_climate
    if climate is None:
        return None
    number = _setpoint(intent.value, climate.set_temperature_range)
    if number is None:
        raise CommandRejected(f"Invalid target temperature: {intent.value}")
    if device.target_temperature == number:
        return None
    return RangeWrite(climate.set_temperature_instance, number)


def quantize_setpoint(value: float, span: TemperatureRange) -> float | None:
    """Nearest in-range grid point for a climate target.

    Home Assistant converts Celsius to Fahrenheit without rounding, so 22°C
    arrives as 71.6. A value already on the grid is unchanged. A value outside
    the range, or exactly halfway between steps, stays invalid.
    """
    exact = _setpoint(value, span)
    if exact is not None:
        return exact
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if not (
        math.isfinite(span.minimum)
        and math.isfinite(span.maximum)
        and math.isfinite(span.precision)
        and span.precision > 0
    ):
        return None
    if number < span.minimum or number > span.maximum:
        return None
    steps = (number - span.minimum) / span.precision
    nearest = round(steps)
    if abs(steps - nearest) >= 0.5 - 1e-9:
        return None
    return _setpoint(span.minimum + nearest * span.precision, span)


def _setpoint(value: float, span: TemperatureRange) -> float | None:
    """Return value when it sits on the discovered grid, otherwise None."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if not (
        math.isfinite(span.minimum)
        and math.isfinite(span.maximum)
        and math.isfinite(span.precision)
        and span.precision > 0
    ):
        return None
    if number < span.minimum or number > span.maximum:
        return None
    steps = (number - span.minimum) / span.precision
    if abs(steps - round(steps)) > 1e-6:
        return None
    return number

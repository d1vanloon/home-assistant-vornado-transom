"""Tests for climate and fan command planning."""

from __future__ import annotations

import asyncio
import math

import pytest

from load_component import load

commands = load("alexa.commands")
endpoints = load("alexa.endpoints")
execution = load("alexa.execution")
models = load("alexa.models")


def _device(
    *,
    power: str | None = "OFF",
    auto_on: bool | None = None,
    climate: bool = True,
    direction: bool = True,
):
    speed_modes = tuple(
        models.ModeBinding("1", str(index), label)
        for index, label in enumerate(("Low", "Medium", "High", "Turbo"), start=1)
    )
    auto_climate = None
    if climate:
        auto_climate = models.AutoClimateControls(
            "4",
            "3",
            models.TemperatureRange(60.0, 90.0, 1.0),
        )
    airflow = None
    if direction:
        airflow = models.DirectionControls(
            "2",
            models.ModeBinding("2", "2", "Direct"),
            models.ModeBinding("2", "1", "Exhaust"),
        )
    return models.FanDevice(
        endpoint_id="endpoint-1",
        appliance_key="abc123",
        name="Bedroom Transom",
        serial_number=None,
        model=None,
        manufacturer=None,
        controls=models.FanControlMap(
            speed_instance="1",
            speed_modes=speed_modes,
            direction=airflow,
            auto_climate=auto_climate,
        ),
        power=power,
        auto_on=auto_on,
    )


def test_fan_state_query_locks_toggle_state_fragment() -> None:
    """The toggle fragment type is ToggleState. A wrong type fails every poll."""
    queries = load("alexa.queries")
    query = queries.QUERY_FAN_STATE
    assert queries.TOGGLE_STATE_TYPE == "ToggleState"
    fragment = """
        ... on ToggleState {
          toggleStateValue
        }
"""
    assert fragment in query
    assert query.count("ToggleState") == 1
    assert "... on Power {" in query
    assert "... on Mode {" in query
    assert "... on RangeValue {" in query


def test_power_and_mode_requests_match_current_bodies() -> None:
    """Power and mode dicts stay the bodies async_set_power and async_set_mode sent."""
    assert commands.feature_request("endpoint-1", commands.PowerWrite(True)) == {
        "endpointId": "endpoint-1",
        "featureName": "power",
        "featureOperationName": "turnOn",
        "payload": {},
    }
    assert commands.feature_request("endpoint-1", commands.PowerWrite(False)) == {
        "endpointId": "endpoint-1",
        "featureName": "power",
        "featureOperationName": "turnOff",
        "payload": {},
    }
    assert commands.feature_request(
        "endpoint-1", commands.ModeWrite("1", "3")
    ) == {
        "endpointId": "endpoint-1",
        "featureName": "mode",
        "featureOperationName": "setMode",
        "instance": "1",
        "payload": {"mode": "3"},
    }


def test_climate_intent_maps_cool_fan_only_and_off() -> None:
    assert commands.climate_intent("cool") == commands.SetHvacCool()
    assert commands.climate_intent("fan_only") == commands.SetHvacFanOnly()
    assert commands.climate_intent("off") == commands.SetHvacOff()
    with pytest.raises(commands.CommandRejected, match="auto"):
        commands.climate_intent("auto")


def test_climate_off_stops_a_running_fan_when_auto_is_off() -> None:
    device = _device(power="ON", auto_on=False)
    assert commands.plan(device, commands.SetHvacOff()) == (
        commands.PowerWrite(False),
    )


def test_climate_off_clears_unknown_auto_before_power_off() -> None:
    device = _device(power="ON", auto_on=None)
    assert commands.plan(device, commands.SetHvacOff()) == (
        commands.ToggleWrite("4", False),
        commands.PowerWrite(False),
    )


def test_climate_off_sends_nothing_when_power_and_auto_are_already_off() -> None:
    device = _device(power="OFF", auto_on=False)
    assert commands.plan(device, commands.SetHvacOff()) == ()


def test_climate_off_clears_unknown_auto_when_power_is_already_off() -> None:
    device = _device(power="OFF", auto_on=None)
    assert commands.plan(device, commands.SetHvacOff()) == (
        commands.ToggleWrite("4", False),
    )


def test_climate_off_only_clears_auto_when_power_is_already_off() -> None:
    device = _device(power="OFF", auto_on=True)
    assert commands.plan(device, commands.SetHvacOff()) == (
        commands.ToggleWrite("4", False),
    )


def test_climate_off_turns_toggle_off_then_power_off() -> None:
    device = _device(power="ON", auto_on=True)
    assert commands.plan(device, commands.SetHvacOff()) == (
        commands.ToggleWrite("4", False),
        commands.PowerWrite(False),
    )


def test_fan_only_disables_auto_and_leaves_the_fan_running() -> None:
    running = _device(power="ON", auto_on=True)
    assert commands.plan(running, commands.SetHvacFanOnly()) == (
        commands.ToggleWrite("4", False),
    )
    stopped = _device(power="OFF", auto_on=True)
    stopped_writes = commands.plan(stopped, commands.SetHvacFanOnly())
    assert stopped_writes == (
        commands.ToggleWrite("4", False),
        commands.PowerWrite(True),
    )
    updated = endpoints.apply_fan_state(
        stopped, commands.expected_states(stopped_writes)
    )
    assert (updated.auto_on, updated.power) == (False, "ON")
    assert commands.plan(updated, commands.SetHvacFanOnly()) == ()


def test_fan_only_from_manual_off_only_turns_power_on() -> None:
    device = _device(power="OFF", auto_on=False)
    assert commands.plan(device, commands.SetHvacFanOnly()) == (
        commands.PowerWrite(True),
    )
    already = _device(power="ON", auto_on=False)
    assert commands.plan(already, commands.SetHvacFanOnly()) == ()


def test_fan_only_when_auto_is_unknown_turns_the_toggle_off() -> None:
    device = _device(power="ON", auto_on=None)
    assert commands.plan(device, commands.SetHvacFanOnly()) == (
        commands.ToggleWrite("4", False),
    )


def test_fan_only_requires_climate_controls() -> None:
    with pytest.raises(commands.CommandRejected):
        commands.plan(_device(climate=False), commands.SetHvacFanOnly())


def test_climate_cool_sets_only_power_and_auto_that_differ() -> None:
    off = _device(power="OFF", auto_on=False)
    assert commands.plan(off, commands.SetHvacCool()) == (
        commands.PowerWrite(True),
        commands.ToggleWrite("4", True),
    )
    idle = _device(power="OFF", auto_on=True)
    assert commands.plan(idle, commands.SetHvacCool()) == (commands.PowerWrite(True),)
    running = _device(power="ON", auto_on=True)
    assert commands.plan(running, commands.SetHvacCool()) == ()


def test_set_target_72_sends_only_the_range() -> None:
    device = _device(power="ON", auto_on=True)
    writes = commands.plan(device, commands.SetTargetTemperature(72))
    assert writes == (commands.RangeWrite("3", 72.0),)
    assert commands.feature_request(device.endpoint_id, writes[0])["payload"] == {
        commands.RANGE_PAYLOAD_KEY: 72.0
    }
    assert commands.RANGE_PAYLOAD_KEY == "rangeValue"
    updated = endpoints.apply_fan_state(device, commands.expected_states(writes))
    assert (updated.power, updated.auto_on, updated.target_temperature) == (
        "ON",
        True,
        72.0,
    )
    device.target_temperature = 72.0
    assert commands.plan(device, commands.SetTargetTemperature(72)) == ()


@pytest.mark.parametrize("value", [72.5, 59, math.nan])
def test_set_target_rejects_off_grid_and_out_of_range(value: float) -> None:
    with pytest.raises(commands.CommandRejected):
        commands.plan(_device(), commands.SetTargetTemperature(value))


def test_converted_celsius_target_snaps_onto_the_fahrenheit_grid() -> None:
    """22°C is 71.6°F. The climate boundary rounds that onto the 1°F grid."""
    span = models.TemperatureRange(60.0, 90.0, 1.0)
    converted = 22 * 9 / 5 + 32
    assert converted == 71.6
    assert commands.quantize_setpoint(converted, span) == 72.0
    assert commands.quantize_setpoint(21 * 9 / 5 + 32, span) == 70.0
    assert commands.quantize_setpoint(72.0, span) == 72.0
    assert commands.quantize_setpoint(72.5, span) is None
    assert commands.quantize_setpoint(59, span) is None
    assert commands.quantize_setpoint(90.4, span) is None
    with pytest.raises(commands.CommandRejected):
        commands.plan(_device(), commands.SetTargetTemperature(converted))


def test_target_with_hvac_mode_applies_that_mode_and_the_setpoint() -> None:
    """A temperature call that names a mode changes only the fields that differ."""
    off = _device(power="OFF", auto_on=False)
    assert commands.plan(off, commands.SetTargetTemperature(72, "off")) == (
        commands.RangeWrite("3", 72.0),
    )
    assert commands.plan(off, commands.SetTargetTemperature(72, "fan_only")) == (
        commands.PowerWrite(True),
        commands.RangeWrite("3", 72.0),
    )
    assert commands.plan(off, commands.SetTargetTemperature(72, "cool")) == (
        commands.PowerWrite(True),
        commands.ToggleWrite("4", True),
        commands.RangeWrite("3", 72.0),
    )
    running = _device(power="ON", auto_on=True)
    running.target_temperature = 72.0
    assert commands.plan(running, commands.SetTargetTemperature(72, "off")) == (
        commands.ToggleWrite("4", False),
        commands.PowerWrite(False),
    )
    with pytest.raises(commands.CommandRejected, match="auto"):
        commands.plan(off, commands.SetTargetTemperature(72, "auto"))


def test_set_target_requires_climate_controls() -> None:
    with pytest.raises(commands.CommandRejected):
        commands.plan(_device(climate=False), commands.SetTargetTemperature(72))


@pytest.mark.parametrize(
    ("power", "auto_on"),
    [("OFF", False), ("OFF", None), ("ON", None)],
)
def test_climate_fan_mode_rejected_when_climate_is_off(
    power: str, auto_on: bool | None
) -> None:
    device = _device(power=power, auto_on=auto_on)
    with pytest.raises(commands.CommandRejected, match="off"):
        commands.plan(device, commands.SetClimateFanMode("High"))


def test_climate_fan_mode_in_cool_or_fan_only_sets_speed() -> None:
    cool_idle = _device(power="OFF", auto_on=True)
    assert commands.plan(cool_idle, commands.SetClimateFanMode("High")) == (
        commands.ModeWrite("1", "3"),
    )
    cool_idle.speed_mode = "3"
    assert commands.plan(cool_idle, commands.SetClimateFanMode("High")) == ()
    fan_only = _device(power="ON", auto_on=False)
    assert commands.plan(fan_only, commands.SetClimateFanMode("High")) == (
        commands.ModeWrite("1", "3"),
    )
    with pytest.raises(commands.CommandRejected):
        commands.plan(fan_only, commands.SetClimateFanMode("Blast"))


def test_fan_preset_while_off_turns_power_on_then_sets_speed() -> None:
    device = _device(power="OFF", auto_on=True)
    device.speed_mode = "3"
    assert commands.plan(device, commands.SelectSpeed("High")) == (
        commands.PowerWrite(True),
    )
    device.speed_mode = None
    assert commands.plan(device, commands.SelectSpeed("High")) == (
        commands.PowerWrite(True),
        commands.ModeWrite("1", "3"),
    )
    already_on = _device(power="ON", auto_on=False)
    assert commands.plan(already_on, commands.SelectSpeed("Low")) == (
        commands.ModeWrite("1", "1"),
    )
    already_on.speed_mode = "1"
    assert commands.plan(already_on, commands.SelectSpeed("Low")) == ()


def test_fan_off_while_cool_clears_auto_before_power() -> None:
    device = _device(power="ON", auto_on=True)
    assert commands.plan(device, commands.TurnOff()) == (
        commands.ToggleWrite("4", False),
        commands.PowerWrite(False),
    )


def test_fan_off_without_climate_controls_only_cuts_power() -> None:
    assert commands.plan(_device(power="ON", climate=False), commands.TurnOff()) == (
        commands.PowerWrite(False),
    )
    assert commands.plan(_device(power="OFF", climate=False), commands.TurnOff()) == ()


def test_fan_on_does_not_touch_auto() -> None:
    device = _device(power="OFF", auto_on=False)
    assert commands.plan(device, commands.TurnOn()) == (commands.PowerWrite(True),)
    running = _device(power="ON", auto_on=True)
    assert commands.plan(running, commands.TurnOn()) == ()


def test_fan_off_while_cool_publishes_climate_off_immediately() -> None:
    """The fan switch must leave the climate card off before the next poll."""
    device = _device(power="ON", auto_on=True)
    published: list = []

    async def send(write: object) -> None:
        return None

    asyncio.run(
        execution.CommandGate().run(
            "abc123",
            lambda: device,
            commands.TurnOff(),
            send,
            published.append,
        )
    )
    assert len(published) == 1
    assert published[0].power == "OFF"
    assert published[0].auto_on is False
    assert endpoints.climate_hvac_mode(published[0]) == "off"


def test_empty_climate_off_does_not_publish() -> None:
    """An Off plan with nothing to send must not mark the fan available."""
    device = _device(power="OFF", auto_on=False)
    device.available = False
    published: list = []

    async def send(write: object) -> None:
        raise AssertionError(write)

    asyncio.run(
        execution.CommandGate().run(
            "abc123",
            lambda: device,
            commands.SetHvacOff(),
            send,
            published.append,
        )
    )
    assert published == []
    assert device.available is False


def test_failed_setpoint_keeps_the_power_and_auto_writes() -> None:
    """A cool-and-temperature call that fails on the range keeps power and auto."""
    current = _device(power="OFF", auto_on=False)
    published: list = []

    async def send(write: object) -> None:
        nonlocal current
        if isinstance(write, commands.PowerWrite):
            current = _device(power="OFF", auto_on=False)
            current.air_temperature = 71.0
        if isinstance(write, commands.RangeWrite):
            raise models.AlexaApiError("range failed")

    with pytest.raises(models.AlexaApiError, match="range failed"):
        asyncio.run(
            execution.CommandGate().run(
                "abc123",
                lambda: current,
                commands.SetTargetTemperature(72, "cool"),
                send,
                published.append,
            )
        )
    assert len(published) == 1
    assert published[0].power == "ON"
    assert published[0].auto_on is True
    assert published[0].target_temperature is None
    assert published[0].air_temperature == 71.0


def test_a_failed_first_write_publishes_nothing() -> None:
    device = _device(power="OFF", auto_on=False)
    published: list = []

    async def send(write: object) -> None:
        raise models.AlexaApiError("down")

    with pytest.raises(models.AlexaApiError, match="down"):
        asyncio.run(
            execution.CommandGate().run(
                "abc123",
                lambda: device,
                commands.SetHvacCool(),
                send,
                published.append,
            )
        )
    assert published == []


def test_a_connection_error_keeps_writes_that_succeeded() -> None:
    """Power and auto remain published when the cool setpoint request cannot connect."""

    class CannotConnect(Exception):
        pass

    device = _device(power="OFF", auto_on=False)
    published: list = []

    async def send(write: object) -> None:
        if isinstance(write, commands.RangeWrite):
            raise CannotConnect("socket closed")

    with pytest.raises(CannotConnect, match="socket closed"):
        asyncio.run(
            execution.CommandGate().run(
                "abc123",
                lambda: device,
                commands.SetTargetTemperature(72, "cool"),
                send,
                published.append,
                (CannotConnect,),
            )
        )
    assert published[0].power == "ON"
    assert published[0].auto_on is True
    assert published[0].target_temperature is None


def test_a_poll_started_before_a_command_keeps_the_command() -> None:
    """An in-flight poll must not publish the snapshot it took before the command."""

    async def scenario() -> None:
        gate = execution.CommandGate()
        device = _device(power="OFF", auto_on=False)
        started = {"abc123": gate.epoch("abc123")}

        def publish(updated) -> None:
            nonlocal device
            device = updated

        async def send(write: object) -> None:
            return None

        await gate.run(
            "abc123",
            lambda: device,
            commands.SetHvacCool(),
            send,
            publish,
        )
        stale = _device(power="OFF", auto_on=None)
        merged = await gate.merge_poll(started, {"abc123": stale}, lambda key: device)
        assert merged["abc123"].auto_on is True
        assert merged["abc123"].power == "ON"

        fresh = _device(power="ON", auto_on=True)
        fresh.air_temperature = 70.0
        current = await gate.merge_poll(
            {"abc123": gate.epoch("abc123")},
            {"abc123": fresh},
            lambda key: device,
        )
        assert current["abc123"].air_temperature == 70.0

    asyncio.run(scenario())


def test_cancellation_publishes_writes_that_finished() -> None:
    """Cancelling a later write keeps the earlier ones and blocks a stale poll."""

    async def scenario() -> None:
        gate = execution.CommandGate()
        device = _device(power="OFF", auto_on=False)
        started = {"abc123": gate.epoch("abc123")}
        published: list = []

        async def send(write: object) -> None:
            if isinstance(write, commands.RangeWrite):
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await gate.run(
                "abc123",
                lambda: device,
                commands.SetTargetTemperature(72, "cool"),
                send,
                published.append,
            )
        assert published[0].power == "ON"
        assert published[0].auto_on is True
        stale = _device(power="OFF", auto_on=None)
        merged = await gate.merge_poll(
            started, {"abc123": stale}, lambda key: published[0]
        )
        assert merged["abc123"].auto_on is True
        assert merged["abc123"].power == "ON"

    asyncio.run(scenario())


def test_commands_for_one_fan_run_one_at_a_time() -> None:
    """Off waits until Auto publishes, so it does not plan against the old state."""

    async def scenario() -> None:
        lane = execution.CommandGate()
        device = _device(power="OFF", auto_on=False)
        sent: list = []
        first_write = asyncio.Event()

        def publish(updated) -> None:
            nonlocal device
            device = updated

        async def send(write: object) -> None:
            sent.append(write)
            if len(sent) == 1:
                first_write.set()
                await asyncio.sleep(0)

        async def turn_auto_on() -> None:
            await lane.run(
                "abc123",
                lambda: device,
                commands.SetHvacCool(),
                send,
                publish,
            )

        async def turn_auto_off() -> None:
            await first_write.wait()
            await lane.run(
                "abc123",
                lambda: device,
                commands.SetHvacOff(),
                send,
                publish,
            )

        await asyncio.gather(turn_auto_on(), turn_auto_off())
        assert [type(write) for write in sent] == [
            commands.PowerWrite,
            commands.ToggleWrite,
            commands.ToggleWrite,
            commands.PowerWrite,
        ]
        assert sent[2].on is False
        assert sent[3].on is False
        assert device.auto_on is False
        assert device.power == "OFF"

    asyncio.run(scenario())


def test_direction_maps_forward_to_direct_and_reverse_to_exhaust() -> None:
    device = _device()
    assert commands.plan(device, commands.SelectDirection(False)) == (
        commands.ModeWrite("2", "2"),
    )
    assert commands.plan(device, commands.SelectDirection(True)) == (
        commands.ModeWrite("2", "1"),
    )
    device.direction_mode = "2"
    assert commands.plan(device, commands.SelectDirection(False)) == ()
    with pytest.raises(commands.CommandRejected):
        commands.plan(_device(direction=False), commands.SelectDirection(False))

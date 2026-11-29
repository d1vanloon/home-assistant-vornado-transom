# Transom on Alexa

`tests/fixtures/transom_alexa.json` is one Alexa Nexus reading of a Vornado Transom. Names, serial numbers, and endpoint ids in that file are placeholders. `A1AZ0VKGUB06NH` is the product type Alexa returns as the model. It identifies the product, not one unit.

## Endpoint

The display category is `FAN`. Enablement is `ENABLED`. Manufacturer text is Vornado. The legacy appliance type is `FAN`. `friendlyDescription` is `Vornado Transom`. `connectedVia` is `Wi-Fi`.

`features` has eight entries. `power` is the only entry with operations, and those operations are `turnOn` and `turnOff`. Every other entry sets `operations` to null. No `features` entry carries an instance. Instance strings are on `legacyAppliance.capabilities`, and again on the polled feature state.

## Capabilities

`Alexa.PowerController` has no instance. The supported property is `powerState`. `readOnly` is false.

`Alexa.ModeController` instance `1` is named Fan Speed and Speed. It is ordered and writable. The mode values are strings.

- `1` is named Low, Minimum, Min, and Level One.
- `2` is named Medium and Level Two.
- `3` is named High and Level Three.
- `4` is named Turbo, Level Four, Maximum, and Max.

`Alexa.ModeController` instance `2` is named Direction and Wind. It is ordered and writable.

- `1` is named Exhaust and Outlet.
- `2` is named Direct and inlet.

`Alexa.RangeController` instance `3` is named Set Temperature and Temperature. It is writable. The range is 60 to 90 degrees, and the precision is 1. The presets are 60 Low, 70 Medium, 80 High, and 90 Maximum.

`Alexa.RangeController` instance `5` is named Air Temperature. `readOnly` is true. The range is 0 to 100 degrees, and the precision is 1.

`Alexa.ToggleController` instance `4` is named Auto, Automatic, and Autoclimate. The supported property is `toggleState`. `readOnly` is false.

`Alexa.EndpointHealth` has no instance. The supported property is `connectivity`. The payload sets `readOnly` to false.

## Fan state while off

`fan_state.features` is the parsed state from the same read. The toggle value from Alexa is not in the file.

- `power` is `OFF`.
- Mode instance `1` is `0`.
- Mode instance `2` is `0`.
- Range instance `3` is `0`.
- Range instance `5` is `72`.

`0` is not a supported mode value. The fan was off. `0` is also below the set-temperature range of 60 to 90. The fold stores those as no speed, no direction, and no target temperature. Air temperature `72` stays `72.0`.

## Bindings

Discovery keeps this endpoint. Speed uses ModeController instance `1`. The preset labels are the first text of each mode, Low, Medium, High, and Turbo. The Alexa mode strings are `1`, `2`, `3`, and `4`.

Direction uses ModeController instance `2`. Direct is Alexa mode `2`. Exhaust is Alexa mode `1`. Forward sends Direct. Reverse sends Exhaust.

Air temperature uses RangeController instance `5`. The sensor reports degrees Fahrenheit.

Set temperature uses RangeController instance `3`. The discovered range is 60 to 90 degrees, and the precision is 1.

Auto uses ToggleController instance `4`.

Both bindings are required for the climate entity. It is named Auto climate, with HVAC modes off, cool, and fan only, target temperature from the set-temperature range, and fan modes that are the same speed labels as the fan entity. The card shows that speed, and accepts a new one, in cool and in fan only. A speed change while the climate entity is off is rejected, and a speed change does not turn power on. Cool is power on with auto on. Fan only is power on with auto off. Off is power off and auto off. A command sends each of those controls only when the reported value is missing or different. Auto on with power off still reads as cool, with action off. The action is fan when `powerState` is on and off when `powerState` is off. This reading has no separate running property. When the device reports no setpoint, the card still shows the range minimum so the setpoint control is present. Setting a temperature writes the range only, unless the same call also sets an HVAC mode. Direction stays on the fan entity. The fan entity remains the manual on/off and speed control. Turning that fan off uses the same off pair as climate off, so the climate card leaves cool immediately.

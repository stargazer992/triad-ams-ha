"""Per-room bass / treble / balance sliders (added in v0.2.0, ported from the Control4 fork's Triad sliders)."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import protocol
from .const import CONF_HOST, DOMAIN
from .coordinator import TriadConfigEntry, TriadCoordinator

# kind -> icon (the names come from translations/en.json, entity.number.<kind>)
ICONS = {"bass": "mdi:speaker", "treble": "mdi:music-clef-treble", "balance": "mdi:scale-balance"}


def room_device_info(coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int) -> DeviceInfo:
    """Identical to the room's media player, so every entity of a room lands on one device whichever platform loads first."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_out{output}")},
        name=coordinator.outputs[output],
        manufacturer="Triad",
        model="AMS audio matrix",
        via_device_id=coordinator.hub_device_id,
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )


async def async_setup_entry(hass: HomeAssistant, entry: TriadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    entities: list[NumberEntity] = [
        TriadTone(coordinator, entry, out, kind)
        for out in sorted(coordinator.outputs)
        for kind in protocol.EQ_KINDS
    ]
    entities.extend(
        TriadPeqBand(coordinator, entry, out, kind)
        for out in sorted(coordinator.outputs)
        for kind in protocol.PEQ_KINDS
    )
    for out in sorted(coordinator.outputs):
        entities.append(TriadMaxVolume(coordinator, entry, out))
        entities.append(TriadTurnOnVolume(coordinator, entry, out))
    for inp in sorted(coordinator.inputs):
        entities.append(TriadInputGain(coordinator, entry, inp))
    async_add_entities(entities)


class TriadTone(CoordinatorEntity[TriadCoordinator], NumberEntity):
    """One tone control of one room. Sits on the same device as the room's media player."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = protocol.EQ_MIN_DB
    _attr_native_max_value = protocol.EQ_MAX_DB
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "dB"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int, kind: str) -> None:
        super().__init__(coordinator)
        self._output = output
        self._kind = kind
        self._attr_translation_key = kind
        self._attr_icon = ICONS[kind]
        self._attr_unique_id = f"{entry.entry_id}_out{output}_{kind}"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def native_value(self) -> float | None:
        return self.coordinator.eq.get(self._output, {}).get(self._kind)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_eq(self._output, self._kind, value)


class TriadPeqBand(CoordinatorEntity[TriadCoordinator], NumberEntity):
    """One 5-band parametric EQ gain slider of one room."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = protocol.EQ_MIN_DB
    _attr_native_max_value = protocol.EQ_MAX_DB
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_icon = "mdi:tune-vertical"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int, kind: str) -> None:
        super().__init__(coordinator)
        self._output = output
        self._kind = kind
        self._attr_translation_key = kind
        self._attr_unique_id = f"{entry.entry_id}_out{output}_{kind}"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def native_value(self) -> float | None:
        return self.coordinator.peq.get(self._output, {}).get(self._kind)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_peq(self._output, self._kind, value)


class TriadMaxVolume(CoordinatorEntity[TriadCoordinator], NumberEntity):
    """Per-room hardware maximum volume cap (0..100%)."""

    _attr_has_entity_name = True
    _attr_translation_key = "max_volume"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = protocol.VOLUME_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_icon = "mdi:volume-high"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int) -> None:
        super().__init__(coordinator)
        self._output = output
        self._attr_unique_id = f"{entry.entry_id}_out{output}_max_volume"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def native_value(self) -> float | None:
        val = self.coordinator.max_volume.get(self._output)
        return float(val) if val is not None else None

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_max_volume(self._output, int(round(value)))


class TriadTurnOnVolume(CoordinatorEntity[TriadCoordinator], NumberEntity):
    """Per-room hardware default turn-on volume (0..100%)."""

    _attr_has_entity_name = True
    _attr_translation_key = "turn_on_volume"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = protocol.VOLUME_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_icon = "mdi:volume-medium"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int) -> None:
        super().__init__(coordinator)
        self._output = output
        self._attr_unique_id = f"{entry.entry_id}_out{output}_turn_on_volume"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def native_value(self) -> float | None:
        val = self.coordinator.turn_on_volume.get(self._output)
        return float(val) if val is not None else None

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_turn_on_volume(self._output, int(round(value)))


class TriadInputGain(CoordinatorEntity[TriadCoordinator], NumberEntity):
    """Per-input hardware gain trim (0..+12 dB) attached to the Triad AMS hub device."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = protocol.INPUT_GAIN_MIN_DB
    _attr_native_max_value = protocol.INPUT_GAIN_MAX_DB
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_icon = "mdi:audio-input-stereo-minijack"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, input_number: int) -> None:
        super().__init__(coordinator)
        self._input = input_number
        label = coordinator.inputs.get(input_number, f"Input {input_number}")
        self._attr_name = f"Input {input_number} ({label}) Gain"
        self._attr_unique_id = f"{entry.entry_id}_in{input_number}_gain"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Triad AMS",
            manufacturer="Triad",
            model="AMS audio matrix",
            configuration_url=f"http://{entry.data[CONF_HOST]}",
        )

    @property
    def native_value(self) -> float | None:
        return self.coordinator.input_gains.get(self._input)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_input_gain(self._input, value)

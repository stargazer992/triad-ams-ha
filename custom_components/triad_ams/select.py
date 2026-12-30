"""Per-room 5-band PEQ center frequency and Q factor selects."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import protocol
from .coordinator import TriadConfigEntry, TriadCoordinator
from .number import room_device_info


async def async_setup_entry(hass: HomeAssistant, entry: TriadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = []
    for out in sorted(coordinator.outputs):
        for kind in protocol.PEQ_FREQ_KINDS:
            entities.append(TriadPeqFreq(coordinator, entry, out, kind))
        for kind in protocol.PEQ_Q_KINDS:
            entities.append(TriadPeqQ(coordinator, entry, out, kind))
    async_add_entities(entities)


class TriadPeqFreq(CoordinatorEntity[TriadCoordinator], SelectEntity):
    """Center frequency of one PEQ band."""

    _attr_has_entity_name = True
    _attr_options = list(protocol.PEQ_FREQS)
    _attr_icon = "mdi:sine-wave"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int, kind: str) -> None:
        super().__init__(coordinator)
        self._output = output
        self._kind = kind
        self._attr_translation_key = kind
        self._attr_unique_id = f"{entry.entry_id}_out{output}_{kind}"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def current_option(self) -> str | None:
        return self.coordinator.peq_freq.get(self._output, {}).get(self._kind)

    @property
    def available(self) -> bool:
        return super().available and self.current_option is not None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_peq_freq(self._output, self._kind, option)


class TriadPeqQ(CoordinatorEntity[TriadCoordinator], SelectEntity):
    """Q factor (bandwidth) of one PEQ band."""

    _attr_has_entity_name = True
    _attr_options = list(protocol.PEQ_QS)
    _attr_icon = "mdi:chart-bell-curve"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int, kind: str) -> None:
        super().__init__(coordinator)
        self._output = output
        self._kind = kind
        self._attr_translation_key = kind
        self._attr_unique_id = f"{entry.entry_id}_out{output}_{kind}"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def current_option(self) -> str | None:
        return self.coordinator.peq_q.get(self._output, {}).get(self._kind)

    @property
    def available(self) -> bool:
        return super().available and self.current_option is not None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_peq_q(self._output, self._kind, option)

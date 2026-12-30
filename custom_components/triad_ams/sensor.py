"""Per-room diagnostic sensors (hardware group)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import TriadConfigEntry, TriadCoordinator
from .number import room_device_info


async def async_setup_entry(hass: HomeAssistant, entry: TriadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(TriadGroup(coordinator, entry, out) for out in sorted(coordinator.outputs))


class TriadGroup(CoordinatorEntity[TriadCoordinator], SensorEntity):
    """Hardware group assignment reported by the Triad AMS."""

    _attr_has_entity_name = True
    _attr_translation_key = "hardware_group"
    _attr_icon = "mdi:speaker-multiple"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TriadCoordinator, entry: TriadConfigEntry, output: int) -> None:
        super().__init__(coordinator)
        self._output = output
        self._attr_unique_id = f"{entry.entry_id}_out{output}_group"
        self._attr_device_info = room_device_info(coordinator, entry, output)

    @property
    def native_value(self) -> str | None:
        return self.coordinator.groups.get(self._output)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

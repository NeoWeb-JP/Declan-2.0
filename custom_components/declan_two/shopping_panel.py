"""Register the Shopping sidebar panel: Declan's shopping list for use in the shop.

Open to every Home Assistant user, not just admins, so the whole household can
use it on their phones. It shares the frontend folder the Declan panel serves.
"""
from homeassistant.components import panel_custom

from .native_panel import (
    ASSET_PATH,
    FRONTEND,
    async_register_native_panel,
    panel_version,
)

PANEL_PATH = "declan-shopping"
DATA_KEY = "declan_two_shopping_panel_registered"


async def async_register_shopping_panel(hass):
    """Register once; the static frontend folder comes with the Declan panel."""
    if hass.data.get(DATA_KEY):
        return
    await async_register_native_panel(hass)
    version = await hass.async_add_executor_job(panel_version, FRONTEND / "shopping.js")
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name="declan-shopping-panel",
        frontend_url_path=PANEL_PATH,
        sidebar_title="Shopping",
        sidebar_icon="mdi:cart-outline",
        module_url=f"{ASSET_PATH}/shopping.js?v={version}",
        require_admin=False,
        embed_iframe=False,
    )
    hass.data[DATA_KEY] = True

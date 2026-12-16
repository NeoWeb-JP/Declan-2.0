"""Register the Recipe sidebar page: the recipe Declan put up, for the kitchen kiosk.

Open to every Home Assistant user, so a kiosk signed in as a non-admin user can
show it. Declan opens it on a kiosk through Kiosk Satellite's Dashboard view
select (its option is the page's path, ``declan-recipe``).
"""
from homeassistant.components import panel_custom

from .native_panel import (
    ASSET_PATH,
    FRONTEND,
    async_register_native_panel,
    panel_version,
)

PANEL_PATH = "declan-recipe"
DATA_KEY = "declan_two_recipe_panel_registered"


async def async_register_recipe_panel(hass):
    """Register once; the static frontend folder comes with the Declan panel."""
    if hass.data.get(DATA_KEY):
        return
    await async_register_native_panel(hass)
    version = await hass.async_add_executor_job(panel_version, FRONTEND / "recipe.js")
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name="declan-recipe-panel",
        frontend_url_path=PANEL_PATH,
        sidebar_title="Recipe",
        sidebar_icon="mdi:chef-hat",
        module_url=f"{ASSET_PATH}/recipe.js?v={version}",
        require_admin=False,
        embed_iframe=False,
    )
    hass.data[DATA_KEY] = True

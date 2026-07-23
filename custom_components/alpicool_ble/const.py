from homeassistant.const import Platform

DOMAIN = "alpicool_ble"
PLATFORMS = [Platform.CLIMATE, Platform.SENSOR, Platform.SELECT, Platform.SWITCH]
UPDATE_INTERVAL_SECONDS = 30
BATTERY_SAVER_OPTIONS = ["low", "medium", "high"]

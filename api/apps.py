"""
AppConfig — loads station data once at server startup.
This ensures the first API request is fast (no cold-start penalty).
"""

import logging
import threading
from django.apps import AppConfig

logger = logging.getLogger(__name__)


class ApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'api'

    def ready(self):
        """
        Called once when Django starts.
        Loads the CSV in a background thread so the server starts
        accepting requests immediately while data loads in parallel.
        Typical load time: < 1 second for 8,000 stations.
        """
        from django.conf import settings
        from .data_loader import station_store

        def _load():
            try:
                logger.info("Loading fuel station data in background...")
                station_store.load(settings.FUEL_DATA_PATH)
                logger.info(f"✓ Fuel station data ready: {station_store.count} stations")
            except Exception as e:
                logger.error(f"Failed to load station data: {e}")

        # Background thread — don't block server startup
        t = threading.Thread(target=_load, daemon=True, name="StationDataLoader")
        t.start()

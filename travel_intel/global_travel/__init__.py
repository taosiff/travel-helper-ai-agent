"""
Phase 8 International Travel Expansion Package:
Uses the exact unified geographic & RAG schema for Bangladesh-origin global travel
without country-specific hardcoded subsystems.
"""

from travel_intel.global_travel.ingestion import ingest_international_country
from travel_intel.global_travel.registry import (
    register_international_country,
    seed_global_baselines,
)
from travel_intel.global_travel.visa import check_bd_origin_visa

__all__ = [
    "check_bd_origin_visa",
    "ingest_international_country",
    "register_international_country",
    "seed_global_baselines",
]

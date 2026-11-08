"""Shared integration constants (without Home Assistant imports)."""

DOMAIN = "adaptive_solar"
NAME = "Adaptive Solar"
CONF_SITE = "site"
UPDATE_SECONDS = 300
WEATHER_CACHE_SECONDS = 3600
SENSOR_MAX_AGE_SECONDS = 900
MAX_ENERGY_GAP_SECONDS = 900
COUNTER_PLAUSIBILITY_WINDOW_SECONDS = 60
COUNTER_PENDING_WAIT_SECONDS = 900
MEASUREMENT_CONTRACT = "counter-lineage-support-v2"
MAX_MEASUREMENT_SINGLE_GAP_SECONDS = 1.0
MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR = 5.0
# Partial targets are not continuity claims: preserve disjoint valid native
# pieces, but never across a hole longer than 4m48s, even in a long target.
# The separate >=92% coverage gate budgets ALL missing time including edges.
MAX_PARTIAL_MEASUREMENT_GAP_SECONDS = 288
RETENTION_DAYS = 120
MAX_ARCHIVE_ROWS = 60000
MAX_TRAINING_ROWS = 30000
MAX_MEASUREMENT_PARTS = 200000
MAX_MEASUREMENT_PARTS_PER_ROW = 10000
MEASUREMENT_DETAIL_SECONDS = 60

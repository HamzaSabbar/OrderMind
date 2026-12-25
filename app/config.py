from datetime import UTC, date, datetime
from pathlib import Path

from dotenv import dotenv_values

SNAPSHOT = datetime(2027, 3, 7, 8, tzinfo=UTC)
LAST_TRANSPORT_DEPARTURE = date(2027, 3, 24)
config = dotenv_values(Path(__file__).resolve().parents[1] / ".env")

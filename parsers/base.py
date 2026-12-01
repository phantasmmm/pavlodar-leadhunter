"""Abstract contracts and normalized DTOs for free open-data lead sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from services.boundary import BoundaryArea
    from services.category_mapper import CategoryProfile


class DataSourceError(Exception):
    """Structured error raised by an open data source (Overture / OpenStreetMap)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        is_rate_limit: bool = False,
        is_timeout: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.is_rate_limit = is_rate_limit
        self.is_timeout = is_timeout


@dataclass(slots=True)
class ParsedCompany:
    external_id: str
    source: str  # "overture" | "openstreetmap"
    name: str
    alternate_names: list[str] = field(default_factory=list)
    primary_raw_category: str | None = None
    basic_category: str | None = None
    secondary_categories: list[str] = field(default_factory=list)
    address: str | None = None
    locality: str | None = None
    phone: str | None = None
    phones: list[str] = field(default_factory=list)
    website: str | None = None
    websites: list[str] = field(default_factory=list)
    socials: list[str] = field(default_factory=list)
    email: str | None = None
    source_url: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    confidence: float | None = None
    operating_status: str | None = None
    dataset_version: str | None = None
    source_updated_at: str | None = None
    raw_sources: list[dict[str, Any]] = field(default_factory=list)
    osm_tags: dict[str, str] = field(default_factory=dict)
    contacts_available: bool = True


@dataclass(slots=True)
class SourceFetchResult:
    source: str
    items: list[ParsedCompany]
    total_scanned: int
    dataset_version: str | None = None
    warnings: list[str] = field(default_factory=list)


class BaseOpenDataSource(ABC):
    """Abstract base class for pluggable free open-data catalog providers."""

    source_name: str = "base"

    @abstractmethod
    async def fetch_places(
        self,
        *,
        boundary: BoundaryArea,
        target_categories: list[CategoryProfile],
        custom_query: str | None = None,
        max_results: int = 500,
        force_refresh: bool = False,
    ) -> SourceFetchResult:
        """Fetch organizations strictly filtered to the given city boundary."""

    async def close(self) -> None:
        """Release underlying network/DB resources."""

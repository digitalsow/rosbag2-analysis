"""Query OpenStreetMap features with bounded retries and response checks."""
from __future__ import annotations

import logging
import time
from typing import Tuple, List

import requests


class OverpassClientError(RuntimeError):
    """The map query failed or the response could not be decoded."""


class OverpassClient:
    """
    Lightweight client for querying OpenStreetMap Overpass API.

    Features
    --------
    - automatic retries with exponential backoff
    - JSON validation
    - connection reuse via requests.Session
    - structured logging
    """

    def __init__(
        self,
        base_url: str = "https://overpass-api.de/api/interpreter",
        timeout_connect: float = 10,
        timeout_read: float = 300,
        max_retries: int = 5,
    ):
        self.base_url = base_url
        self.timeout = (timeout_connect, timeout_read)
        self.max_retries = max_retries
        self.session = requests.Session()
        self.logger = logging.getLogger(__name__)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def fetch_water_boundaries(
        self,
        lat_min: float,
        lon_min: float,
        lat_max: float,
        lon_max: float,
    ) -> Tuple[List[float], List[float], List[List[float]], List[List[float]]]:
        """
        Fetch all OSM geometries tagged natural=water within bounding box.
        Returns flattened coords + segmented coords.
        """

        query = self._build_query(lat_min, lon_min, lat_max, lon_max)
        data = self._request(query)
        return self._extract_boundaries(data)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    def _build_query(self, lat_min, lon_min, lat_max, lon_max) -> str:
        bbox = f"{lat_min},{lon_min},{lat_max},{lon_max}"
        return f"""
        [out:json];
        (
          nwr[natural="water"]({bbox});
        );
        out geom qt;
        node(w);
        out skel qt;
        """

    def _request(self, query: str) -> dict:
        last_exc = None

        for attempt in range(1, self.max_retries + 1):
            try:
                r = self.session.get(
                    self.base_url,
                    params={"data": query},
                    timeout=self.timeout,
                )

                if r.status_code != 200:
                    snippet = (r.text or "")[:300].replace("\n", " ")
                    raise OverpassClientError(f"HTTP {r.status_code}: {snippet}")

                ctype = (r.headers.get("Content-Type") or "").lower()
                if "json" not in ctype:
                    snippet = (r.text or "")[:300].replace("\n", " ")
                    raise OverpassClientError(f"Non-JSON response ({ctype}): {snippet}")

                return r.json()

            except Exception as e:
                last_exc = e
                sleep_s = min(2 ** (attempt - 1), 20)
                self.logger.warning(
                    "Overpass request failed (attempt %s/%s): %s — retry in %.1fs",
                    attempt,
                    self.max_retries,
                    e,
                    sleep_s,
                )
                time.sleep(sleep_s)

        raise OverpassClientError("Overpass request failed after retries") from last_exc

    # ------------------------------------------------------------------
    def _extract_boundaries(self, data: dict):
        elements = data.get("elements", [])

        boundaries_lat = []
        boundaries_lon = []
        boundaries_lat_list = []
        boundaries_lon_list = []

        for element in elements:

            if "geometry" in element:
                lat_temp = []
                lon_temp = []

                for coord in element["geometry"]:
                    lat = coord["lat"]
                    lon = coord["lon"]

                    boundaries_lat.append(lat)
                    boundaries_lon.append(lon)

                    lat_temp.append(lat)
                    lon_temp.append(lon)

                boundaries_lat_list.append(lat_temp)
                boundaries_lon_list.append(lon_temp)

            if "members" in element:
                for member in element["members"]:
                    geom = member.get("geometry")
                    if not geom:
                        continue

                    lat_temp = []
                    lon_temp = []

                    for coord in geom:
                        lat = coord["lat"]
                        lon = coord["lon"]

                        boundaries_lat.append(lat)
                        boundaries_lon.append(lon)

                        lat_temp.append(lat)
                        lon_temp.append(lon)

                    boundaries_lat_list.append(lat_temp)
                    boundaries_lon_list.append(lon_temp)

        return boundaries_lat, boundaries_lon, boundaries_lat_list, boundaries_lon_list

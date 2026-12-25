"""Delivery time (PRD 6.4)."""
import math

SPEED_KMH = 25

# Average restaurant location per city, used when a profile has no coordinates.
CITY_CENTRES = {
    "Bengaluru": (12.9680, 77.5871),
    "Chennai": (13.0689, 80.2747),
    "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804),
    "Mumbai": (19.0590, 72.8782),
    "Pune": (18.5116, 73.8745),
}

ALIASES = {"bangalore": "Bengaluru"}


def find_city(name: str) -> str | None:
    """The city's proper name, whatever the case, or None if Twiggy isn't there."""
    name = name.strip().lower()
    return ALIASES.get(name) or next((c for c in CITY_CENTRES if c.lower() == name), None)


def travel_minutes(profile, restaurant) -> int:
    if profile.lat is None or profile.lng is None:
        lat, lng = CITY_CENTRES[profile.city]
    else:
        lat, lng = profile.lat, profile.lng
    a, b = math.radians(lat), math.radians(restaurant.lat)
    h = (math.sin((b - a) / 2) ** 2
         + math.cos(a) * math.cos(b) * math.sin(math.radians(restaurant.lng - lng) / 2) ** 2)
    km = 2 * 6371 * math.asin(math.sqrt(h))
    return math.ceil(km / SPEED_KMH * 60)

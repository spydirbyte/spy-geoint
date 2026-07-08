"""
shadow-angle geolocation - the classic technique: measure the sun's
elevation angle from a shadow in a photo, combine with a known/suspected
date, and back-solve for candidate latitudes.

real limitation, not glossed over: at solar noon this gives TWO candidate
latitudes (mirror image north/south of the sub-solar point) since
elevation alone can't tell you which side of the sun you're on - that's
inherent to the geometry, not a bug. disambiguating needs another clue
(season/vegetation hints, or a known cardinal direction in frame).

math is standard solar-position spherical trig, verified against known
reference points (equinox at the equator, solstice at the tropic) in the
test suite rather than just trusted on sight.
"""

import math


def solar_declination(day_of_year):
    """Cooper's equation - degrees. day_of_year is 1-365(6)."""
    return 23.45 * math.sin(math.radians(360 / 365 * (284 + day_of_year)))


def elevation_from_shadow(object_height_px, shadow_length_px):
    """
    Sun elevation angle from a vertical object's height vs its shadow
    length, both measured in the same pixel units. Assumes the object and
    its shadow are both roughly in the photographed plane (no strong
    perspective distortion) - a real simplifying assumption, not
    something this corrects for.
    """
    if shadow_length_px <= 0:
        return None
    return math.degrees(math.atan(object_height_px / shadow_length_px))


def candidate_latitudes(elevation_deg, day_of_year, hour_angle_deg=0.0):
    """
    Solves sin(elevation) = sin(lat)sin(dec) + cos(lat)cos(dec)cos(H) for
    latitude, given a measured elevation, a date (-> declination), and an
    hour angle H (0 = solar noon, the default and the only mode that
    doesn't require already knowing longitude/timezone - see README).

    Returns a list of candidate latitudes in degrees. At H=0 this is
    normally two candidates; away from noon it can still be two, one, or
    zero depending on whether a real solution exists for that combination.
    """
    if not (0 <= elevation_deg <= 90):
        # a shadow implies the sun is above the horizon - elevation outside
        # 0-90 isn't physically meaningful here, and sin() alone can't
        # catch this (sin(95) and sin(85) are numerically identical), so
        # it has to be rejected explicitly rather than left to the trig
        return []

    dec = math.radians(solar_declination(day_of_year))
    elev = math.radians(elevation_deg)
    H = math.radians(hour_angle_deg)

    A = math.sin(dec)
    B = math.cos(dec) * math.cos(H)
    C = math.sin(elev)

    R = math.hypot(A, B)
    if R == 0 or abs(C / R) > 1:
        return []  # no real solution for this combination - e.g. an elevation impossible for this date

    theta = math.atan2(B, A)
    base = math.asin(C / R)

    candidates = []
    for sol in (base - theta, math.pi - base - theta):
        lat = math.degrees(sol)
        # normalize into [-90, 90] and dedupe near-identical solutions
        lat = ((lat + 90) % 360) - 90
        if -90 <= lat <= 90 and not any(abs(lat - existing) < 0.01 for existing in candidates):
            candidates.append(round(lat, 2))

    return sorted(candidates)

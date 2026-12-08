import uuid
from django.conf import settings
from django.db import models

if getattr(settings, "USE_POSTGIS", True):
    from django.contrib.gis.db import models as gis_models
else:
    gis_models = None


class TimeStampedModel(models.Model):
    """Abstract base with UTC created_at and updated_at timestamps."""
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class UUIDTimeStampedModel(TimeStampedModel):
    """Abstract base with non-guessable UUID primary key and UTC timestamps."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


def make_point(lon: float, lat: float):
    """Return a PostGIS Point(lon, lat, srid=4326) when PostGIS is enabled, else None."""
    if gis_models is not None:
        from django.contrib.gis.geos import Point
        return Point(float(lon), float(lat), srid=4326)
    return None
